"""Manage Sparkbox deployments and run inference in the active workspace."""

from __future__ import annotations

import json
from pathlib import Path
from typing import BinaryIO, Optional
from urllib.parse import quote
from uuid import UUID

import click

from ipx import ui
from ipx.app import App, pass_app
from ipx.clickx import IpxGroup

BASE = "/v1/sparkboxes"
MAX_RECIPE_BYTES = 64 * 1024
MAX_PREDICTION_BYTES = 3 * 1024 * 1024


def _management_path(app: App) -> str:
    org = app.org
    return f"/v1/orgs/{quote(org, safe='')}/sparkboxes" if org else BASE


def _show_json(app: App, data: dict) -> None:
    app.out(data, lambda result: ui.console.print_json(data=result))


def _show_deployment(box: dict) -> None:
    ui.console.print(ui.kv_panel("Sparkbox deployment", [
        ("ID", box.get("id")),
        ("Workspace ID", box.get("workspace_id")),
        ("Model", box.get("model_id")),
        ("Revision", box.get("revision")),
        ("Runtime", box.get("runtime")),
        ("Pipeline", box.get("pipeline")),
        ("vCPUs", box.get("vcpus")),
        ("RAM (GiB)", box.get("ram_gib")),
        ("Keep-alive (seconds)", box.get("keep_alive_seconds")),
        ("Phase", box.get("phase") or box.get("state")),
        ("Status", box.get("status_message")),
        ("Ready", box.get("ready")),
        ("Active seconds", box.get("active_seconds")),
        ("Compute credits", box.get("compute_credits")),
    ]))


def _deployment_options(command):
    command = click.option("--artifact", "artifacts", multiple=True,
                           help="Path in the model repository for an IPXml artifact. Repeat for each file.")(command)
    command = click.option("--recipe", type=click.File("rb"), help="IPXml recipe (.yaml, .yml, or .repy).")(command)
    command = click.option("--keep-alive", "keep_alive_seconds", type=click.IntRange(0, 300),
                           default=15, show_default=True, help="Seconds to keep the deployment warm.")(command)
    command = click.option("--ram-gib", type=click.IntRange(1, 8), default=4, show_default=True)(command)
    command = click.option("--vcpus", type=click.IntRange(1, 8), default=2, show_default=True)(command)
    command = click.option("--runtime", default="auto", show_default=True,
                           help="Runtime ID from `ipx spark capabilities`.")(command)
    return click.argument("model")(command)


def _spec(model: str, runtime: str, vcpus: int, ram_gib: int, keep_alive_seconds: int,
          recipe: Optional[BinaryIO], artifacts: tuple[str, ...]) -> dict:
    spec = {"model_id": model.strip(), "runtime": runtime, "vcpus": vcpus, "ram_gib": ram_gib,
            "keep_alive_seconds": keep_alive_seconds}
    if runtime != "ipxml":
        if recipe is not None or artifacts:
            raise click.UsageError("--recipe and --artifact require --runtime ipxml.")
        return spec
    if recipe is None or not artifacts:
        raise click.UsageError("IPXml requires --recipe and at least one --artifact.")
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


@group.command("capabilities")
@pass_app
def capabilities(app: App) -> None:
    """Show workspace availability, runtimes, sizes and rates."""
    if app.org:
        app.require_jwt("Organization Sparkbox capabilities")
    _show_json(app, app.api.get(f"{_management_path(app)}/capabilities", org=False))


@group.command("compatibility")
@_deployment_options
@pass_app
def compatibility(app: App, **options) -> None:
    """Check a model and configuration without starting a deployment."""
    spec = _spec(**options)
    if app.org:
        app.require_jwt("Organization Sparkbox compatibility")
    _show_json(app, app.api.post(f"{_management_path(app)}/compatibility", spec, org=False))


@group.command("list")
@pass_app
def list_(app: App) -> None:
    """List personal or organization deployments."""
    app.require_jwt("Listing Sparkboxes")
    data = app.api.get(_management_path(app), org=False)

    def render(result: dict) -> None:
        boxes = result.get("data") or []
        if not boxes:
            ui.info("No Sparkboxes in this workspace.")
            return
        rows = [(box.get("id"), box.get("model_id"), box.get("runtime"), box.get("phase") or box.get("state"))
                for box in boxes]
        ui.console.print(ui.make_table(["ID", "Model", "Runtime", "Phase"], rows, title="Sparkboxes"))

    app.out(data, render)


@group.command("get")
@click.argument("box_id", type=click.UUID)
@pass_app
def get(app: App, box_id: UUID) -> None:
    """Show a deployment's configuration, progress and readiness."""
    app.require_jwt("Viewing Sparkbox deployments")
    app.out(app.api.get(f"{_management_path(app)}/{box_id}", org=False), _show_deployment)


@group.command("create")
@_deployment_options
@pass_app
def create(app: App, **options) -> None:
    """Queue deployment of MODEL (namespace/model) in the active workspace.

    Build and hosting fees may apply. Active compute is billed separately.
    Use `ipx spark get BOX_ID` to check progress before sending requests.
    """
    spec = _spec(**options)
    app.require_jwt("Creating Sparkboxes")
    workspace = f"organization {app.org}" if app.org else "your personal workspace"
    if not ui.confirm(f"Queue a Sparkbox in {workspace}? Build, hosting and compute charges may apply."):
        raise click.Abort()
    app.out(app.api.post(_management_path(app), spec, org=False), _show_deployment)


@group.command("delete")
@click.argument("box_id", type=click.UUID)
@pass_app
def delete(app: App, box_id: UUID) -> None:
    """Request permanent deletion of a deployment."""
    app.require_jwt("Deleting Sparkboxes")
    workspace = f"organization {app.org}" if app.org else "your personal workspace"
    if not ui.confirm(f"Delete Sparkbox {box_id} from {workspace}?"):
        raise click.Abort()
    result = app.api.delete(f"{_management_path(app)}/{box_id}", org=False)
    app.out(result, lambda _: ui.ok(f"Deletion requested for Sparkbox {box_id}."))


@group.command("chat")
@click.argument("box_id", type=click.UUID)
@click.argument("prompt")
@click.option("--max-tokens", type=click.IntRange(1, 256), default=64, show_default=True)
@pass_app
def chat(app: App, box_id: UUID, prompt: str, max_tokens: int) -> None:
    """Send a single prompt to a text-generation Sparkbox."""
    result = app.api.post("/v1/chat/completions", {
        "model": f"sparkbox/{box_id}", "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens, "stream": False,
    })

    def render(data: dict) -> None:
        choices = data.get("choices") or []
        message = choices[0].get("message", {}) if choices else {}
        if isinstance(message.get("content"), str):
            click.echo(message["content"])
        else:
            ui.console.print_json(data=data)

    app.out(result, render)


@group.command("embed")
@click.argument("box_id", type=click.UUID)
@click.argument("texts", metavar="TEXT...", nargs=-1, required=True)
@pass_app
def embed(app: App, box_id: UUID, texts: tuple[str, ...]) -> None:
    """Generate embeddings for one or more texts."""
    _show_json(app, app.api.post("/v1/embeddings", {"model": f"sparkbox/{box_id}", "input": list(texts)}))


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
        body = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeError, ValueError, RecursionError) as e:
        raise click.BadParameter("expected a readable UTF-8 JSON object", param_hint="--data") from e
    if not isinstance(body, dict):
        raise click.BadParameter("expected a JSON object", param_hint="--data")
    response = app.api.request("POST", f"{BASE}/{box_id}/predict", data=raw,
                               headers={"Content-Type": "application/json"})
    _show_json(app, response.json())


group.alias("deploy", "create")
