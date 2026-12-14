"""Manage Sparkbox deployments and run inference in the active workspace."""

from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path
from typing import BinaryIO, Optional
from urllib.parse import quote, urlsplit
from uuid import UUID, uuid4

import click
from rich.text import Text

from ipx import ui
from ipx.app import App, pass_app
from ipx.clickx import IpxGroup
from ipx.errors import ApiError, IpxError

BASE = "/v1/sparkboxes"
MAX_RECIPE_BYTES = 64 * 1024
MAX_PREDICTION_BYTES = 3 * 1024 * 1024


def _management_path(app: App) -> str:
    org = app.org
    return f"/v1/orgs/{quote(org, safe='')}/sparkboxes" if org else BASE


def _api(app: App):
    api = app.api
    parts = urlsplit(api.base_url)
    if not parts.hostname or (parts.scheme != "https" and (
        parts.scheme != "http" or parts.hostname not in {"localhost", "127.0.0.1", "::1"}
    )):
        raise IpxError("Sparkboxes require HTTPS (except for local loopback development).")
    return api


def _safe_text(value: str) -> str:
    return "".join(ch for ch in value if ch in "\n\t" or (ord(ch) >= 32 and not 127 <= ord(ch) <= 159))


def _literal(value):
    return None if value is None else Text(_safe_text(str(value)))


def _out(app: App, data, render) -> None:
    if app.json:
        click.echo(json.dumps(data, indent=2, ensure_ascii=True, default=str))
    else:
        render(data)


def _show_json(app: App, data: dict) -> None:
    _out(app, data, lambda result: ui.console.print_json(json.dumps(result, ensure_ascii=True)))


def _reject_constant(value):
    raise ValueError(f"Invalid JSON constant: {value}")


def _finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Nonfinite JSON number")
    return number


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def _wait_ready(app: App, box: dict, timeout: int) -> dict:
    box_id = box.get("id")
    try:
        box_id = UUID(str(box_id))
    except ValueError as exc:
        raise IpxError("Create response did not contain a deployment UUID.") from exc
    deadline = time.monotonic() + timeout
    path = f"{_management_path(app)}/{box_id}"
    hint = f"Inspect with ipx spark get {box_id} in the same workspace. Do not create another deployment."
    with ui.status(f"Waiting for Sparkbox {box_id}"):
        while True:
            phase = box.get("phase") or box.get("state")
            if phase in {"failed", "deleting", "deleted", "hosting_due"} or box.get("desired_state") == "deleted":
                raise IpxError(f"Sparkbox {box_id} cannot become ready ({phase}): {box.get('status_message') or 'See deployment details.'}", hint)
            if box.get("ready") is True:
                return box
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise IpxError(f"Timed out waiting for Sparkbox {box_id}.", hint)
            time.sleep(min(3, remaining))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise IpxError(f"Timed out waiting for Sparkbox {box_id}.", hint)
            try:
                box = _api(app).get(path, org=False, timeout=min(30, remaining), same_origin_redirects=True)
            except IpxError as exc:
                raise IpxError(f"Unable to check Sparkbox {box_id}: {exc.message}", hint) from exc


def _show_deployment(box: dict) -> None:
    ui.console.print(ui.kv_panel("Sparkbox deployment", [(key, _literal(value)) for key, value in [
        ("ID", box.get("id")),
        ("Workspace ID", box.get("workspace_id")),
        ("Model", box.get("model_id")),
        ("Revision", box.get("revision")),
        ("Runtime", box.get("runtime")),
        ("Library overrides", ", ".join(f"{k}=={v}" for k,v in sorted((box.get("library_versions") or {}).items())) or "Automatic / default"),
        ("Custom model code", "Enabled" if box.get("trust_remote_code") else "Disabled"),
        ("Extra dependencies", ", ".join(box.get("extra_dependencies") or []) or "None"),
        ("Pipeline", box.get("pipeline")),
        ("vCPUs", box.get("vcpus")),
        ("RAM (GiB)", box.get("ram_gib")),
        ("Keep-alive (seconds)", box.get("keep_alive_seconds")),
        ("Phase", box.get("phase") or box.get("state")),
        ("Status", box.get("status_message")),
        ("Ready", box.get("ready")),
        ("Active seconds", box.get("active_seconds")),
        ("Compute credits", box.get("compute_credits")),
        ("Hosting current", box.get("hosting_current")),
        ("Hosting paid until", box.get("hosting_paid_until")),
    ]]))


def _deployment_options(command):
    command = click.option("--trust-remote-code", is_flag=True, help="Explicitly trust custom model Python code in the isolated Sparkbox.")(command)
    command = click.option("--dependency", "dependencies", multiple=True, help="Extra public PyPI requirement; repeat for each package.")(command)
    command = click.option("--library", "libraries", multiple=True, help="Override an ML library with package==version. Repeat as needed.")(command)
    command = click.option("--artifact", "artifacts", multiple=True,
                           help="Path in the model repository for an IPXml artifact. Repeat for each file.")(command)
    command = click.option("--recipe", type=click.File("rb"), help="IPXml recipe (.yaml, .yml, or .repy).")(command)
    command = click.option("--keep-alive", "keep_alive_seconds", type=click.IntRange(min=0, max=300),
                           default=15, show_default=True, help="Seconds to keep the deployment warm.")(command)
    command = click.option("--ram-gib", type=click.IntRange(min=1, max=8), default=4, show_default=True)(command)
    command = click.option("--vcpus", type=click.IntRange(min=1, max=8), default=2, show_default=True)(command)
    command = click.option("--runtime", default="auto", show_default=True,
                           help="Runtime ID from `ipx spark capabilities`.")(command)
    return click.argument("model")(command)


def _spec(model: str, runtime: str, vcpus: int, ram_gib: int, keep_alive_seconds: int,
          recipe: Optional[BinaryIO], artifacts: tuple[str, ...], libraries: tuple[str, ...] = (), dependencies: tuple[str, ...] = (), trust_remote_code: bool = False) -> dict:
    spec = {"model_id": model.strip(), "runtime": runtime, "vcpus": vcpus, "ram_gib": ram_gib,
            "keep_alive_seconds": keep_alive_seconds}
    if trust_remote_code:
        if runtime not in {"auto", "transformers", "sentence-transformers"}:
            raise click.UsageError("--trust-remote-code requires a Transformers runtime.")
        spec["trust_remote_code"] = True
    if dependencies:
        if runtime not in {"auto", "transformers", "sentence-transformers"}:
            raise click.UsageError("--dependency requires a Transformers runtime.")
        if len(dependencies)>24 or any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.!<>=~+*, -]{0,159}", item) for item in dependencies):
            raise click.BadParameter("use up to 24 public PyPI package requirements", param_hint="--dependency")
        spec["extra_dependencies"] = list(dependencies)
    if libraries:
        if runtime not in {"auto", "transformers", "sentence-transformers"}:
            raise click.UsageError("--library requires a Transformers runtime.")
        allowed = {"torch", "transformers", "sentence-transformers", "safetensors", "tokenizers", "huggingface-hub", "sentencepiece", "torchvision", "torchaudio"}
        versions = {}
        for item in libraries:
            name, sep, version = item.partition("==")
            if not sep or name not in allowed or name in versions or len(version)>64 or not re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,4}){0,3}(?:(?:a|b|rc)[0-9]{1,5})?(?:\.post[0-9]{1,5})?(?:\.dev[0-9]{1,5})?(?:\+[a-z0-9]+(?:[._-][a-z0-9]+)*)?", version, re.ASCII | re.IGNORECASE):
                raise click.BadParameter("expected a unique supported package==exact.version", param_hint="--library")
            versions[name] = version
        spec["library_versions"] = versions
    if runtime != "ipxml":
        if recipe is not None or artifacts:
            raise click.UsageError("--recipe and --artifact require --runtime ipxml.")
        return spec
    if recipe is None and not artifacts:
        return spec
    if recipe is None or not artifacts:
        raise click.UsageError("Provide both --recipe and --artifact, or neither for automatic single-graph IPXml.")
    formats = {".yaml": "yaml", ".yml": "yaml", ".repy": "repy"}
    recipe_format = formats.get(Path(recipe.name).suffix.lower())
    if recipe_format is None:
        raise click.BadParameter("expected a .yaml, .yml, or .repy file", param_hint="--recipe")
    try:
        raw = recipe.read(MAX_RECIPE_BYTES + 1)
        source = raw.decode("utf-8-sig")
    except (OSError, UnicodeError) as e:
        raise click.BadParameter("could not read the recipe as UTF-8", param_hint="--recipe") from e
    if len(raw) > MAX_RECIPE_BYTES or not source.strip() or "\0" in source:
        raise click.BadParameter("expected nonempty UTF-8 text up to 64 KiB", param_hint="--recipe")
    spec.update(recipe_source=source, recipe_format=recipe_format, recipe_files=list(artifacts))
    return spec


@click.group("spark", cls=IpxGroup, section="Cloud", short_help="Manage Sparkboxes and run inference",
             examples=["ipx spark capabilities", "ipx spark compatibility BAAI/bge-small-en-v1.5",
                       "ipx -O acme sparkbox create BAAI/bge-small-en-v1.5", "ipx spark list"])
def group() -> None:
    """Deploy public Hugging Face models on managed CPU inference endpoints.

    Commands use the active account or organization. Use --org to select an
    organization or --personal to use your own workspace. Inference is metered.
    """


def _render_capabilities(result: dict) -> None:
    billing = [
        ("Included deployments", result.get("included_deployments")),
        ("Additional deployment / month (USD)", result.get("additional_deployment_monthly_usd")),
        ("Included builds / day", result.get("free_builds_per_day")),
        ("Build allowance resets", result.get("build_allowance_reset")),
        ("Additional build (USD)", result.get("additional_build_usd")),
        ("Paused compute / second (USD)", result.get("paused_compute_usd_per_second")),
        ("Promotional compute credits", result.get("promotional_compute_credits")),
        ("Pricing status", result.get("pricing_status")),
    ]
    ui.console.print(ui.kv_panel("Sparkbox billing", [(k, _literal(v)) for k, v in billing if v is not None]))
    sizes = result.get("sizes") or []
    if sizes:
        ui.console.print(ui.make_table(["vCPUs", "RAM (GiB)", "USD / second", "USD / hour"], [
            tuple(_literal(size.get(k)) for k in ("vcpus", "ram_gib", "usd_per_second", "usd_per_hour"))
            for size in sizes
        ], title="Active compute rates"))
    ui.console.print_json(json.dumps({k: v for k, v in result.items() if k != "sizes"}, ensure_ascii=True))


@group.command("capabilities")
@pass_app
def capabilities(app: App) -> None:
    """Show workspace availability, runtimes, sizes and rates."""
    app.require_jwt("Sparkbox capabilities")
    _out(app, _api(app).get(f"{_management_path(app)}/capabilities", org=False, same_origin_redirects=True),
         _render_capabilities)


def _check_optional_capabilities(spec: dict, caps: dict) -> None:
    if spec.get("runtime") == "ipxml" and not spec.get("recipe_source") and caps.get("automatic_ipxml_supported") is not True:
        raise IpxError("This Sparkbox server does not support automatic IPXml recipes.")
    if spec.get("trust_remote_code") and caps.get("custom_model_code_supported") is not True:
        raise IpxError("This Sparkbox server does not support custom model code.")
    if spec.get("extra_dependencies") and caps.get("extra_dependencies_supported") is not True:
        raise IpxError("This Sparkbox server does not support extra Python dependencies.")


@group.command("compatibility")
@_deployment_options
@pass_app
def compatibility(app: App, **options) -> None:
    """Check a model and configuration without starting a deployment."""
    spec = _spec(**options)
    app.require_jwt("Sparkbox compatibility")
    api = _api(app)
    if spec.get("trust_remote_code") or spec.get("extra_dependencies") or (spec.get("runtime") == "ipxml" and not spec.get("recipe_source")):
        caps = api.get(f"{_management_path(app)}/capabilities", org=False, same_origin_redirects=True)
        _check_optional_capabilities(spec, caps)
    _show_json(app, api.post(f"{_management_path(app)}/compatibility", spec, org=False,
                            same_origin_redirects=True))


@group.command("list")
@click.option("--cursor", help="Continue from a previous page's cursor.")
@pass_app
def list_(app: App, cursor: str | None) -> None:
    """List one page of personal or organization deployments."""
    app.require_jwt("Listing Sparkboxes")
    if cursor is not None and not 1<=len(cursor)<=100:
        raise IpxError("Invalid Sparkbox list cursor.")
    path = _management_path(app)
    if cursor:
        path += "?cursor=" + quote(cursor, safe="")
    data = _api(app).get(path, org=False, same_origin_redirects=True)

    def render(result: dict) -> None:
        boxes = result.get("data") or []
        if not boxes:
            ui.info("No Sparkboxes in this workspace.")
            return
        rows = [tuple(_literal(value) for value in (box.get("id"), box.get("model_id"), box.get("runtime"),
                                                    box.get("phase") or box.get("state"))) for box in boxes]
        ui.console.print(ui.make_table(["ID", "Model", "Runtime", "Phase"], rows, title="Sparkboxes"))
        if result.get("next_cursor"):
            ui.console.print(Text("More deployments available. Next page: ipx spark list --cursor " + _safe_text(str(result["next_cursor"]))))

    _out(app, data, render)


@group.command("get")
@click.argument("box_id", type=click.UUID)
@pass_app
def get(app: App, box_id: UUID) -> None:
    """Show a deployment's configuration, progress and readiness."""
    app.require_jwt("Viewing Sparkbox deployments")
    _out(app, _api(app).get(f"{_management_path(app)}/{box_id}", org=False,
                            same_origin_redirects=True), _show_deployment)


@group.command("create")
@_deployment_options
@click.option("--wait", is_flag=True, help="Wait until the deployment is ready.")
@click.option("--wait-timeout", type=click.IntRange(min=1), default=900, show_default=True,
              help="Maximum seconds to wait after creation.")
@click.option("--idempotency-key", type=click.UUID, help="Reuse the same UUID to retry an uncertain creation.")
@pass_app
def create(app: App, wait: bool, wait_timeout: int, idempotency_key: Optional[UUID], **options) -> None:
    """Queue deployment of MODEL (namespace/model) in the active workspace.

    Build and hosting fees may apply. Active compute is billed separately.
    Use `ipx spark get BOX_ID` to check progress before sending requests.
    """
    spec = _spec(**options)
    app.require_jwt("Creating Sparkboxes")
    workspace = f"organization {app.org}" if app.org else "your personal workspace"
    api = _api(app)
    if not ui.confirm(f"Queue a Sparkbox in {workspace}? Build, hosting and compute charges may apply."):
        raise click.Abort()
    caps = api.get(f"{_management_path(app)}/capabilities", org=False, same_origin_redirects=True)
    if caps.get("create_idempotency") is not True:
        raise IpxError("This Sparkbox server does not support safe creation retries.",
                       "Upgrade Lightning before creating deployments with this CLI.")
    _check_optional_capabilities(spec, caps)
    key = idempotency_key or uuid4()
    # Print before sending, including in JSON mode (stderr only), so an interrupted
    # command can be retried with the same key instead of creating another box.
    click.echo(f"Sparkbox creation key: {key}", err=True)
    try:
        box = api.post(_management_path(app), spec, org=False, same_origin_redirects=True,
                       headers={"Idempotency-Key": str(key)})
    except IpxError as exc:
        hint = f"Retry only with the same options and --idempotency-key {key}."
        if isinstance(exc, ApiError):
            exc.hint = f"{exc.hint or ''} {hint}".strip()
            raise
        raise IpxError(exc.message, hint) from exc
    if wait:
        box = _wait_ready(app, box, wait_timeout)
    _out(app, box, _show_deployment)


@group.command("delete")
@click.argument("box_id", type=click.UUID)
@pass_app
def delete(app: App, box_id: UUID) -> None:
    """Request permanent deletion of a deployment."""
    app.require_jwt("Deleting Sparkboxes")
    workspace = f"organization {app.org}" if app.org else "your personal workspace"
    if not ui.confirm(f"Delete Sparkbox {box_id} from {workspace}?"):
        raise click.Abort()
    result = _api(app).delete(f"{_management_path(app)}/{box_id}", org=False, same_origin_redirects=True)
    _out(app, result, lambda _: ui.ok(f"Deletion requested for Sparkbox {box_id}."))


@group.command("chat")
@click.argument("box_id", type=click.UUID)
@click.argument("prompt")
@click.option("--max-tokens", type=click.IntRange(1, 256), default=64, show_default=True)
@pass_app
def chat(app: App, box_id: UUID, prompt: str, max_tokens: int) -> None:
    """Send a single prompt to a text-generation Sparkbox."""
    if not 1 <= len(prompt) <= 8192:
        raise click.BadParameter("expected 1–8192 characters", param_hint="PROMPT")
    result = _api(app).post("/v1/chat/completions", {
        "model": f"sparkbox/{box_id}", "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens, "stream": False,
    }, same_origin_redirects=True)

    def render(data: dict) -> None:
        choices = data.get("choices") or []
        message = choices[0].get("message", {}) if choices else {}
        if isinstance(message.get("content"), str):
            click.echo(_safe_text(message["content"]))
        else:
            ui.console.print_json(json.dumps(data, ensure_ascii=True))

    _out(app, result, render)


@group.command("embed")
@click.argument("box_id", type=click.UUID)
@click.argument("texts", metavar="TEXT...", nargs=-1, required=True)
@pass_app
def embed(app: App, box_id: UUID, texts: tuple[str, ...]) -> None:
    """Generate embeddings for one or more texts."""
    if len(texts) > 32 or any(not 1 <= len(item) <= 8192 for item in texts) or sum(map(len, texts)) > 32768:
        raise click.BadParameter("expected up to 32 nonempty texts, each at most 8192 characters and 32768 total",
                                 param_hint="TEXT")
    _show_json(app, _api(app).post("/v1/embeddings", {"model": f"sparkbox/{box_id}", "input": list(texts)},
                                 same_origin_redirects=True))


@group.command("predict")
@click.argument("box_id", type=click.UUID)
@click.option("-d", "--data", required=True, help="JSON object, @file.json, or @- to read stdin.")
@pass_app
def predict(app: App, box_id: UUID, data: str) -> None:
    """Run a prediction for a pipeline or IPXml recipe using named JSON inputs."""
    try:
        if data.startswith("@"):
            with click.open_file(data[1:], "rb") as source:
                raw = source.read(MAX_PREDICTION_BYTES + 1)
        else:
            raw = data.encode("utf-8")
        if len(raw) > MAX_PREDICTION_BYTES:
            raise click.BadParameter("JSON input must be at most 3 MiB", param_hint="--data")
        body = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant, parse_float=_finite_float, object_pairs_hook=_unique_object)
    except (OSError, UnicodeError, ValueError, RecursionError) as e:
        raise click.BadParameter("expected a readable UTF-8 JSON object", param_hint="--data") from e
    if not isinstance(body, dict):
        raise click.BadParameter("expected a JSON object", param_hint="--data")
    response = _api(app).request("POST", f"{BASE}/{box_id}/predict", data=raw,
                                 headers={"Content-Type": "application/json"}, same_origin_redirects=True)
    _show_json(app, response.json())


group.alias("deploy", "create")
