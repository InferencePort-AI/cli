"""Root command: global options, command registration and top-level error handling."""

from __future__ import annotations

import sys
from typing import Optional

import click

from ipx import __version__, ui
from ipx.app import App
from ipx.clickx import IpxGroup
from ipx.errors import IpxError


@click.group(cls=IpxGroup, context_settings={"help_option_names": ["-h", "--help"], "max_content_width": 110},
             help="""The InferencePort AI command line.

Chat with cloud and local models, generate images, video, audio and 3D, manage organizations, host a model
server and keep your models and imports in sync with the desktop app — all from one binary.""",
             examples=[
                 "ipx auth login",
                 "ipx gen chat",
                 "ipx p2g image \"a lighthouse at dawn\" -o lighthouse.jpg",
                 "ipx model pull llama3.2 && ipx local chat llama3.2",
                 "ipx auth context acme && ipx org members list",
                 "ipx shield scan -f prompt.txt --fail-on review",
                 "ipx featherless deploy Qwen/Qwen2.5-7B-Instruct",
                 "ipx agent chat acme-bot/support",
                 "ipx mcp council reason \"…\" --tier basic",
                 "ipx usage get",
             ])
@click.option("--json", "json_out", is_flag=True, envvar="IPX_JSON", help="Machine-readable JSON output.")
@click.option("-O", "--org", help="Run this command in an organization (slug), overriding the saved context.")
@click.option("--personal", is_flag=True, help="Ignore the organization context for this command.")
@click.option("--base-url", envvar="IPX_BASE_URL", help="API endpoint (default https://api.inferenceport.ai).")
@click.option("-q", "--quiet", is_flag=True, help="Only print results and errors.")
@click.option("-y", "--yes", is_flag=True, help="Assume yes for confirmation prompts.")
@click.option("--no-color", is_flag=True, help="Disable colour output.")
@click.version_option(__version__, "-V", "--version", prog_name="ipx", message="ipx %(version)s")
@click.pass_context
def root(ctx: click.Context, json_out: bool, org: Optional[str], personal: bool, base_url: Optional[str],
         quiet: bool, yes: bool, no_color: bool) -> None:
    ui.configure(json_out=json_out, quiet=quiet, yes=yes, no_color=no_color)
    ctx.obj = App(json_out=json_out, org=org, personal=personal, base_url=base_url)


def _register() -> None:
    from ipx.commands import (
        agent,
        auth,
        bucket,
        config_cmd,
        featherless,
        gen,
        imports,
        local,
        mcp,
        misc,
        model,
        org,
        p2g,
        server,
        shield,
        sparkbox,
        usage,
    )

    for mod in (auth, bucket, org, usage, p2g, gen, shield, sparkbox, featherless,
                agent, mcp, model, local, server, imports, config_cmd, misc):
        for cmd in mod.COMMANDS if hasattr(mod, "COMMANDS") else [mod.group]:
            root.add_command(cmd)
    root.alias("sparkbox", "spark")


def _prepare_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


_HOIST_FLAGS = {"--json", "--no-color", "--personal", "--yes", "-y", "--quiet"}
_HOIST_VALUE = {"--org", "-O", "--base-url"}


def hoist_globals(argv: list) -> list:
    """Let global options appear anywhere (`ipx usage get --json`) by moving them in front of the command.

    Everything after a literal `--` is left alone, and only unambiguous flags are hoisted (not `-q`, which
    `ipx api` uses for query parameters).
    """
    front: list = []
    rest: list = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--":
            rest.extend(argv[i:])
            break
        if a in _HOIST_FLAGS:
            front.append(a)
        elif a in _HOIST_VALUE and i + 1 < len(argv):
            front.extend([a, argv[i + 1]])
            i += 1
        elif a.split("=", 1)[0] in _HOIST_VALUE and "=" in a:
            front.append(a)
        else:
            rest.append(a)
        i += 1
    return front + rest


def main(argv: Optional[list] = None) -> None:
    _prepare_streams()
    _register()
    try:
        code = root.main(args=hoist_globals(list(sys.argv[1:] if argv is None else argv)), standalone_mode=False, prog_name="ipx")
        # With standalone_mode=False click *returns* the code of a click.exceptions.Exit instead of raising it.
        if isinstance(code, int) and code:
            sys.exit(code)
    except click.exceptions.Exit as e:
        sys.exit(e.exit_code)
    except click.Abort:
        ui.err.print("\n[muted]Cancelled.[/muted]")
        sys.exit(130)
    except click.UsageError as e:
        hint = f"Try `{e.ctx.command_path} --help`." if e.ctx else None
        ui.fail(e.format_message(), hint)
        sys.exit(2)
    except click.ClickException as e:
        ui.fail(e.format_message())
        sys.exit(e.exit_code)
    except IpxError as e:
        ui.render_error(e)
        sys.exit(e.code)
    except KeyboardInterrupt:
        ui.err.print("\n[muted]Cancelled.[/muted]")
        sys.exit(130)
    except BrokenPipeError:
        sys.exit(0)
    except UnicodeDecodeError:
        ui.fail("That file is not UTF-8 text.", "Convert it to UTF-8 and try again.")
        sys.exit(1)
    except OSError as e:
        # A file the user named is missing, is a folder, cannot be written, the disk is full...
        ui.fail(f"{e.filename}: {e.strerror}" if e.filename and e.strerror else str(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
