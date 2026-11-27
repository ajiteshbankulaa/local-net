import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import webbrowser

from . import mcp, setup
from .app import Dashboard
from .config import DATA, MODELS, PRESETS, THINKING, load_settings, powershell_command, runtime_args, save_settings, settings, thinking_settings
from .engine import model_ids
from .runtime import download_model, hardware


def output(value):
    print(json.dumps(value, indent=2, ensure_ascii=False))


def desktop_browser():
    for application, path in (
        ("msedge", "Microsoft/Edge/Application/msedge.exe"),
        ("chrome", "Google/Chrome/Application/chrome.exe"),
    ):
        if binary := shutil.which(application):
            return binary
        for name in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            if os.getenv(name):
                candidate = Path(os.environ[name]) / path
                if candidate.is_file():
                    return str(candidate)
    raise ValueError("Windows app mode requires Microsoft Edge or Chrome. Browser mode uses your default browser.")


def serve(args):
    binary = desktop_browser() if args.mode == "desktop" else None
    with Dashboard(args.port) as dashboard:
        print(f"Local Net is running at {dashboard.origin}", flush=True)
        config = load_settings()
        if config["auto_start"] and config["gguf"]:
            def autostart():
                try:
                    if model_ids(config):
                        return
                except (OSError, ValueError):
                    pass
                try:
                    dashboard.runtime.start(config)
                except (OSError, ValueError) as exc:
                    print(f"Local Net runtime: {exc}", file=sys.stderr, flush=True)
            threading.Thread(target=autostart, daemon=True).start()
        if binary:
            subprocess.Popen([binary, "--app=" + dashboard.origin, "--user-data-dir=" + str(DATA / "desktop")])
        elif not args.no_open:
            threading.Thread(target=webbrowser.open, args=(dashboard.origin,), daemon=True).start()
        try:
            dashboard.serve_forever()
        except KeyboardInterrupt:
            print("\nStopping dashboard.")
        finally:
            dashboard.runtime.stop()


def overrides(config, args):
    if args.preset:
        levels = {"fast": "low", "balanced": "medium", "deep": "ultra high"}
        config.update(PRESETS[args.preset], profile=args.preset, thinking=levels[args.preset])
    if args.thinking:
        config.update(thinking_settings(args.thinking, config["context"], config["budget"]), profile="custom")
    for item in args.setting:
        key, marker, value = item.partition("=")
        if not marker or key not in config:
            raise ValueError(f"Pass NAME=VALUE for an existing setting: {item!r}")
        if isinstance(config[key], str):
            config[key] = value
        else:
            config[key] = json.loads(value)
    return settings(config)


def parser():
    cli = argparse.ArgumentParser(prog="python -m harness", description="Local Net")
    commands = cli.add_subparsers(dest="mode")
    browser = commands.add_parser("serve", help="start the browser dashboard")
    browser.add_argument("--no-open", action="store_true")
    desktop = commands.add_parser("desktop", help="start a standalone Windows app window")
    for launch in (browser, desktop):
        launch.add_argument("--port", type=int, default=9731)
    commands.add_parser("doctor", help="display hardware, Git, and model connection")
    model = commands.add_parser("model", help="list or download a GGUF")
    model.add_argument("id", nargs="?", choices=MODELS)
    runtime = commands.add_parser("runtime", help="print or start the local llama.cpp command")
    runtime.add_argument("action", choices=["command", "start"])
    configure = commands.add_parser("config", help="show or update saved settings")
    configure.add_argument("--preset", choices=PRESETS)
    configure.add_argument("--thinking", choices=THINKING)
    configure.add_argument("--setting", action="append", default=[], metavar="NAME=VALUE")
    plugins = commands.add_parser("mcp", help="import MCP configuration or use a stdio tool")
    plugins.add_argument("action", choices=["config", "import", "list", "call"])
    plugins.add_argument("value", nargs="?", help="configuration path or server name")
    plugins.add_argument("tool", nargs="?")
    plugins.add_argument("--args", default="{}")
    return cli


def main():
    cli = parser()
    args = cli.parse_args()
    setup.packages_on_path()
    mode = args.mode or "serve"
    if args.mode is None:
        args.port = 9731
        args.no_open = False
    try:
        if mode in {"serve", "desktop"}:
            serve(args)
        elif mode == "doctor":
            info = hardware()
            try:
                info["models"] = model_ids(load_settings())
            except (ValueError, OSError) as exc:
                info["model_status"] = str(exc)
            output(info)
        elif mode == "model":
            if args.id:
                print(f"Saved to {download_model(args.id)}")
            else:
                output(MODELS)
        elif mode == "runtime":
            command = runtime_args(load_settings())
            if args.action == "start":
                return subprocess.call(command)
            print(powershell_command(command))
        elif mode == "config":
            value = overrides(load_settings(), args)
            if args.preset or args.thinking or args.setting:
                save_settings(value)
            output(value)
        elif mode == "mcp":
            if args.action == "config":
                output(mcp.load())
            elif not args.value:
                raise ValueError("Provide a configuration path or server name.")
            elif args.action == "import":
                output(mcp.save(json.loads(Path(args.value).read_text(encoding="utf-8-sig"))))
            elif args.action == "list":
                output(mcp.tools(args.value))
            else:
                output(mcp.invoke(args.value, args.tool, json.loads(args.args)))
        else:
            cli.print_help()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"Local Net: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
