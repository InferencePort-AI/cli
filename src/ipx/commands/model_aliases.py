"""Manage cloud workspace aliases (not local Ollama aliases)."""
from urllib.parse import urlencode

import click

from ipx import ui
from ipx.app import App, pass_app
from ipx.clickx import IpxGroup

PATH = "/v1/model-aliases"

def alias_path(name):
    if name.lower().startswith(("agent/", "hf/")):
        raise click.BadParameter("Model IDs starting with agent/ or hf/ are reserved")
    if not name or len(name) > 200 or name != name.strip() or any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise click.BadParameter("Enter a nonempty model ID of at most 200 characters without surrounding whitespace or control characters")
    return PATH + "/item?" + urlencode({"name": name})

def render_one(data):
    ui.console.print(ui.kv_panel("Workspace model alias", [("Model ID", data.get("model")), ("Target", data.get("target_model"))]))

@click.group("alias", cls=IpxGroup, short_help="Manage cloud workspace model aliases",
             examples=["ipx p2g alias list", "ipx p2g alias create production lightning"])
def group():
    """Stable model IDs for the active personal or organization workspace."""

@group.command("list")
@pass_app
def list_(app: App):
    app.require_jwt("Model aliases")
    data = app.api.get(PATH)
    aliases = data["aliases"]
    app.out(aliases, lambda rows: ui.console.print(ui.make_table(
        ["Model ID", "Target"], [(x.get("model"), x.get("target_model")) for x in rows],
        title="Workspace model aliases")) if rows else ui.info("No workspace model aliases."))

@group.command("show")
@click.argument("name")
@pass_app
def show(app: App, name: str):
    app.require_jwt("Model aliases")
    app.out(app.api.get(alias_path(name)), render_one)

@group.command("create")
@click.argument("name")
@click.argument("target_model")
@pass_app
def create(app: App, name: str, target_model: str):
    app.require_jwt("Model aliases")
    app.out(app.api.post(alias_path(name), {"target_model": target_model}), render_one)

@group.command("update")
@click.argument("name")
@click.argument("target_model")
@pass_app
def update(app: App, name: str, target_model: str):
    app.require_jwt("Model aliases")
    app.out(app.api.put(alias_path(name), {"target_model": target_model}), render_one)

@group.command("delete")
@click.argument("name")
@pass_app
def delete(app: App, name: str):
    app.require_jwt("Model aliases")
    path = alias_path(name)
    if not ui.confirm("Delete model alias " + name + "? Requests using it will fail."):
        raise click.Abort()
    app.out(app.api.delete(path), lambda d: ui.ok("Deleted " + str(d.get("model", name))))
