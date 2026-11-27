from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4
from zipfile import BadZipFile
import hmac
import json
import re
import secrets
import sqlite3
import subprocess
import threading
import time

from . import library, mcp, setup, studio
from .config import (DATA, MODELS, PRESETS, ROOT, THINKING, delete_blueprint, load_blueprints,
                     load_settings, powershell_command, runtime_args, save_blueprint, save_settings,
                     thinking_settings, modal_inference, modal_planner)
from .engine import DEMO_TASK, Run, api as engine_api, model_ids, safe_path
from .runtime import Runtime, autotune_hardware, hardware
from .studio_store import StudioStore, text as studio_text


RUNS = DATA / "runs"
UI = ROOT / "ui"
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/studio.js": ("studio.js", "text/javascript; charset=utf-8"),
    "/markdown.js": ("markdown.js", "text/javascript; charset=utf-8"),
    "/pipeline.js": ("pipeline.js", "text/javascript; charset=utf-8"),
}
def array(value, name, limit):
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError(f"{name} must be a list of up to {limit} entries.")
    return value


def text_list(value, name, limit, width):
    result = array(value, name, limit)
    if any(not isinstance(item, str) or not item.strip() or len(item) > width for item in result):
        raise ValueError(f"{name} entries must be nonempty text up to {width} characters.")
    return [item.strip() for item in result]


def validated_task(values):
    if values.get("demo") is True:
        return dict(DEMO_TASK)
    goal = values.get("goal", "")
    repo = values.get("repo", "")
    if not isinstance(goal, str) or not goal.strip() or len(goal) > 4000:
        raise ValueError("Describe the task in 1–4000 characters.")
    if not isinstance(repo, str) or not repo.strip() or len(repo) > 1000:
        raise ValueError("Enter the repository folder.")
    path = Path(repo).expanduser()
    if not path.is_absolute() or not path.is_dir():
        raise ValueError("Enter an existing, absolute repository folder.")
    targets = text_list(values.get("targets", []), "Edit targets", 32, 260)
    for name in targets:
        safe_path(name)
    checks = array(values.get("checks", []), "Verification commands", 12)
    for check in checks:
        if (not isinstance(check, list) or not 1 <= len(check) <= 32
                or any(not isinstance(arg, str) or "\0" in arg or len(arg) > 1000 for arg in check)
                or not check[0].strip()):
            raise ValueError('Each verification command must be a JSON array, e.g. ["python","-m","unittest"].')
    tools = array(values.get("mcp", []), "MCP tools", 4)
    for tool in tools:
        if (not isinstance(tool, dict) or set(tool) != {"server", "tool", "arguments"}
                or not all(isinstance(tool[key], str) and tool[key].strip() for key in ("server", "tool"))
                or not isinstance(tool["arguments"], dict)):
            raise ValueError("Each MCP call must have a server, tool, and arguments object.")
    return dict(goal=goal.strip(), repo=str(path.resolve()), targets=targets, checks=checks, demo=False,
                allow_cloud=values.get("allow_cloud") is True, mcp=tools,
                docs=text_list(values.get("docs", []), "Documentation URLs", 4, 1000),
                memory_notes=text_list(values.get("memory_notes", []), "Memory notes", 7, 300))


def prepare_run(task, config, cancel_event=None, publish=None):
    use_modal = task.get("use_modal") is True and task.get("demo") is not True
    hybrid = task.get("hybrid") is True and task.get("demo") is not True
    task = validated_task(task)
    if hybrid:
        config = {**config, "planner": modal_planner(config)}
        task["allow_cloud"] = False
    elif use_modal:
        config = modal_inference(config)
        task["allow_cloud"] = False
    directory = RUNS / uuid4().hex
    directory.mkdir(parents=True)
    return Run(directory, task, config, cancel_event=cancel_event, publish=publish)


class Dashboard(ThreadingHTTPServer):
    allow_reuse_address = False

    def __init__(self, port):
        super().__init__(("127.0.0.1", port), Handler)
        self.origin = f"http://127.0.0.1:{self.server_port}"
        self.token = secrets.token_hex(24)
        self.runtime = Runtime()
        self.worker = None
        self.studio_worker = None
        self.cancel_studio = None
        self.lock = threading.RLock()
        self.setup_state = {"status": "idle", "stage": "", "message": "", "warning": ""}
        self.studio = StudioStore()
        self.active_space = None
        self.live = None
        self.live_changed = threading.Condition(self.lock)
        self.pending_approval = None
        self.stop_routines = threading.Event()
        self.routines_worker = threading.Thread(target=self.run_routines, daemon=True)
        self.routines_worker.start()

    def server_close(self):
        self.stop_routines.set()
        if self.cancel_studio:
            self.cancel_studio.set()
        if self.pending_approval:
            self.pending_approval["event"].set()
        mcp.POOL.close_all()
        super().server_close()

    def run_routines(self):
        while not self.stop_routines.wait(3):
            with self.lock:
                if self.is_busy() or self.setup_state["status"] == "running":
                    continue
                try:
                    config = load_settings()
                    row = self.studio.claim()
                    if row:
                        self.start_conversation(row["space"], row["goal"], config, row["id"])
                except (ValueError, OSError, sqlite3.Error):
                    continue

    def is_studio_busy(self):
        return self.studio_worker is not None and self.studio_worker.is_alive()

    def is_busy(self):
        return self.is_studio_busy() or (self.worker is not None and self.worker.is_alive())

    def start_conversation(self, space_id, message, config=None, routine_id=None, controls=None):
        with self.lock:
            if self.is_studio_busy() or self.setup_state["status"] == "running":
                raise ValueError("Wait for the active conversation turn to finish or cancel it.")
            space = self.studio.get(space_id)
            message = studio_text(message, "Message", 10_000)
            config = config or load_settings()
            if controls is not None:
                if not isinstance(controls, dict):
                    raise ValueError("Invalid message controls.")
                thinking = controls.get("thinking", "")
                model_profile = controls.get("model_profile", "")
                use_modal = controls.get("use_modal") is True and routine_id is None
                hybrid = controls.get("hybrid") is True and routine_id is None
                subagent_model_profile = controls.get("subagent_model_profile", "")
                thinking_mode = controls.get("thinking_mode", config.get("thinking_mode", "auto"))
                thinking_budget = controls.get("thinking_budget", config.get("thinking_budget", -1))
                thinking_steer = controls.get("thinking_steer", config.get("thinking_steer", ""))
                count = controls.get("candidates", 1)
                temperature = controls.get("temperature", config["temperature"])
                steer = controls.get("steer", False)
                direction = controls.get("direction", "")
                if (not isinstance(thinking, str) or thinking and thinking not in THINKING
                        or thinking_mode not in ("auto", "on", "off")
                        or type(thinking_budget) is not int or not -1 <= thinking_budget <= 4096
                        or not isinstance(thinking_steer, str) or len(thinking_steer) > 600
                        or type(count) is not int or not 1 <= count <= 3
                        or type(temperature) not in (int, float) or not 0 <= temperature <= 1.5
                        or type(steer) is not bool or direction not in ("", "concise", "explore", "verify", "act")):
                    raise ValueError("Check the message controls.")
                config = {
                    **config,
                    "temperature": temperature,
                    "draft_count": count,
                    "manual_steer": steer,
                    "direction": direction,
                    "thinking_mode": thinking_mode,
                    "thinking_budget": thinking_budget,
                    "thinking_steer": thinking_steer.strip(),
                    **({"subagent_model_profile": str(subagent_model_profile).strip()[:40]} if subagent_model_profile else {}),
                }
                if model_profile and not use_modal:
                    mp = str(model_profile).strip()
                    if mp.startswith("gguf:"):
                        chosen_gguf = mp[5:]
                        if chosen_gguf != config.get("gguf") and Path(chosen_gguf).is_file():
                            config = autotune_hardware({**config, "gguf": chosen_gguf})["settings"]
                            if self.runtime.snapshot()["managed"]:
                                self.runtime.stop()
                                time.sleep(0.4)
                            self.runtime.start(config)
                            deadline = time.monotonic() + 20
                            while time.monotonic() < deadline:
                                try:
                                    if model_ids(config):
                                        break
                                except Exception:
                                    pass
                                time.sleep(0.4)
                    else:
                        space = {**space, "options": {**space["options"], "model_profile": mp[:40]}}
                if thinking:
                    effort = thinking_settings(thinking, config["context"], config["budget"])
                    config.update(budget=effort["budget"], output=effort["output"])
                    index = list(THINKING).index(thinking)
                    options = space["options"]
                    options["steps"] = (0, 1, 1, 2, 3, 4, 5, 6, 7, 8)[index]
                    options["strategy"] = "compact" if index < 3 else "deep" if index >= 5 else "balanced"
                if hybrid:
                    config = {**config, "planner": modal_planner(config)}
                elif use_modal:
                    config = modal_inference(config)
            self.studio.append(space_id, "user", message, {"routine": routine_id} if routine_id else None)
            self.active_space = space_id
            cancel_event = threading.Event()
            self.cancel_studio = cancel_event
            self.live = {"phase": "preparing", "text": "", "reasoning": "", "metrics": {}, "approval": None, "revision": 0}

            def publish(phase, text):
                with self.live_changed:
                    if self.live is None or (self.live["phase"] == phase and self.live["text"] == text):
                        return
                    self.live = {
                        **self.live,
                        "phase": phase,
                        "text": text,
                        "revision": self.live["revision"] + 1,
                    }
                    self.live_changed.notify_all()

            def telemetry_cb(reasoning=None, metrics=None):
                with self.live_changed:
                    if self.live is None:
                        return
                    updated = {**self.live, "revision": self.live["revision"] + 1}
                    if reasoning is not None:
                        updated["reasoning"] = reasoning
                    if metrics is not None:
                        updated["metrics"] = metrics
                    self.live = updated
                    self.live_changed.notify_all()

            def approval_cb(srv, tool, arguments):
                event = threading.Event()
                aid = secrets.token_hex(6)
                decision = {"approved": False}
                payload = {"id": aid, "server": srv, "tool": tool, "arguments": arguments}
                with self.live_changed:
                    self.pending_approval = {"id": aid, "event": event, "decision": decision}
                    if self.live is not None:
                        self.live = {
                            **self.live,
                            "phase": "awaiting approval",
                            "approval": payload,
                            "revision": self.live["revision"] + 1,
                        }
                        self.live_changed.notify_all()
                try:
                    deadline = time.monotonic() + 120
                    while time.monotonic() < deadline and not cancel_event.is_set():
                        if event.wait(0.25):
                            break
                    return bool(decision["approved"]) and not cancel_event.is_set()
                finally:
                    with self.live_changed:
                        if self.pending_approval and self.pending_approval["id"] == aid:
                            self.pending_approval = None
                        if self.live is not None and self.live.get("approval", {}) and self.live["approval"].get("id") == aid:
                            self.live = {**self.live, "approval": None, "revision": self.live["revision"] + 1}
                            self.live_changed.notify_all()

            def work():
                try:
                    session = studio.Session(self.studio, space, config)
                    answer, details = session.reply(
                        message,
                        publish,
                        cancel_event=cancel_event,
                        approval_cb=approval_cb,
                        telemetry_cb=telemetry_cb,
                    )
                    self.studio.append(space_id, "assistant", answer, details)
                    if routine_id:
                        self.studio.finish(routine_id, "completed")
                except Exception as exc:
                    self.studio.append(space_id, "error", str(exc) or type(exc).__name__)
                    if routine_id:
                        self.studio.finish(routine_id, "failed")
                finally:
                    with self.lock:
                        self.active_space = None
                        self.live = None
                        self.pending_approval = None
                        self.cancel_studio = None
                        self.live_changed.notify_all()

            self.studio_worker = threading.Thread(target=work, daemon=True)
            self.worker = self.studio_worker
            self.studio_worker.start()
            return {"pending": True}

    def start_setup(self, choices, rag_only=False, attachments_only=False):
        with self.lock:
            if self.setup_state["status"] == "running":
                raise ValueError("Setup is already in progress.")
            if self.is_busy():
                raise ValueError("Wait for the active run before changing the runtime.")
            if self.runtime.snapshot()["download"].get("status") == "downloading":
                raise ValueError("Wait for the current model download before starting setup.")
            self.setup_state = {"status": "running", "stage": "start", "message": "Preparing setup",
                                "warning": "", "kind": "attachments" if attachments_only else "rag" if rag_only else "runtime"}

        def report(stage, message, received=0, total=0):
            with self.lock:
                if stage == "warning":
                    self.setup_state["warning"] = message
                else:
                    self.setup_state.update(stage=stage, message=message, received=received, total=total)

        def perform_setup():
            try:
                if attachments_only:
                    report("attachments", "Installing the local PDF parser")
                    setup.install_attachments()
                elif rag_only:
                    report("rag", "Installing optional CPU embeddings and AST parsers")
                    setup.install_packages(report)
                    config = load_settings()
                    config["embedding"] = config["embedding"] or "BAAI/bge-small-en-v1.5"
                    save_settings(config)
                else:
                    setup.install(choices, self.runtime, report)
                with self.lock:
                    message = ("Attachment tools are ready." if attachments_only else
                               "RAG is ready." if rag_only else "Local model connected.")
                    self.setup_state.update(status="ready", message=message)
            except (OSError, ValueError, subprocess.SubprocessError, RuntimeError, BadZipFile) as exc:
                with self.lock:
                    self.setup_state.update(status="failed", message=str(exc))

        threading.Thread(target=perform_setup, daemon=True).start()
        return dict(self.setup_state)



class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        return

    def respond(self, payload, content_type, status=200, filename=None):
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
                             "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            return

    def json(self, value, status=200):
        self.respond(json.dumps(value, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", status)

    def local(self, mutation):
        if self.headers.get("Host") != self.server.origin.removeprefix("http://"):
            return False
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            return False
        if mutation:
            return (self.headers.get("Origin") == self.server.origin
                    and hmac.compare_digest(self.headers.get("X-LocalNet-Token", ""), self.server.token))
        return True

    def do_GET(self):
        self.dispatch(False)

    def do_POST(self):
        self.dispatch(True)

    def dispatch(self, mutation):
        if not self.local(mutation):
            self.json({"error": "Open the dashboard at its 127.0.0.1 URL."}, 403)
            return
        path = urlsplit(self.path).path
        try:
            if mutation:
                size = int(self.headers.get("Content-Length", 0))
                limit = 23 * 1024**2 if path == "/api/studio/upload" else 128_000
                if not 0 < size <= limit or self.headers.get_content_type() != "application/json":
                    raise ValueError("The JSON request was empty or exceeded its size limit.")
                values = json.loads(self.rfile.read(size))
                if not isinstance(values, dict):
                    raise ValueError("Expected a JSON object.")
                self.json(self.post(path, values))
            elif path.startswith("/api/studio/live/"):
                self.stream_turn(path.rsplit("/", 1)[-1])
            elif path in STATIC:
                file, content_type = STATIC[path]
                self.respond((UI / file).read_bytes(), content_type)
            elif path.startswith("/api/studio/file/"):
                source = self.server.studio.source(path.rsplit("/", 1)[-1])
                if source["kind"] == "folder":
                    raise FileNotFoundError("Download an individual attachment or artifact.")
                filename = re.sub(r"[^A-Za-z0-9_. -]", "_", Path(source["name"]).name) or "attachment"
                self.respond(Path(source["location"]).read_bytes(), "application/octet-stream", filename=filename)
            elif path.startswith("/api/studio/memory/"):
                parts = path.split("/")
                if len(parts) != 6 or parts[5] not in {"json", "md"}:
                    raise FileNotFoundError("Choose JSON or Markdown memory export.")
                space = self.server.studio.get(parts[4])
                notes = self.server.studio.notes(space["id"])
                if parts[5] == "json":
                    payload = json.dumps({"space": space["title"], "entries": notes}, ensure_ascii=False, indent=2)
                    self.respond(payload.encode("utf-8"), "application/json", filename="memory.json")
                else:
                    payload = f"# {space['title']}\n\n" + "\n\n".join(
                        f"## {note['kind'].title()} ({note['state']})\n\n{note['content']}" for note in notes)
                    self.respond(payload.encode("utf-8"), "text/markdown; charset=utf-8", filename="memory.md")
            else:
                self.json(self.get(path))
        except FileNotFoundError as exc:
            self.json({"error": str(exc)}, 404)
        except (ValueError, OSError, KeyError, sqlite3.Error, subprocess.SubprocessError) as exc:
            self.json({"error": str(exc)}, 400)

    def stream_turn(self, space):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        revision = -1
        try:
            while True:
                with self.server.live_changed:
                    live = self.server.live if self.server.active_space == space else None
                    if live and live["revision"] == revision:
                        self.server.live_changed.wait(timeout=8)
                        live = self.server.live if self.server.active_space == space else None
                if not live:
                    self.wfile.write(b'data: {"phase":"done"}\n\n')
                    self.wfile.flush()
                    return
                if live["revision"] != revision:
                    self.wfile.write(b"data: " + json.dumps(live).encode() + b"\n\n")
                    revision = live["revision"]
                else:
                    self.wfile.write(b": keepalive\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

    def get(self, path):
        server = self.server
        if path == "/api/studio":
            return {"spaces": server.studio.list(), "active": server.active_space,
                    "pdf": setup.pdf_available()}
        if path.startswith("/api/studio/space/"):
            return {**server.studio.detail(path.rsplit("/", 1)[-1]), "active": server.active_space}
        if path == "/api/bootstrap":
            return {"token": server.token, "settings": load_settings(), "presets": PRESETS,
                    "thinking": THINKING, "models": MODELS, "runtime": server.runtime.snapshot(),
                    "setup": dict(server.setup_state), "rag_installed": (setup.PACKAGES / ".ready").exists(),
                    "blueprints": load_blueprints(), "mcp_status": mcp.POOL.status()}
        if path == "/api/status":
            return {"runtime": server.runtime.snapshot(),
                    "studio_busy": server.is_studio_busy(),
                    "active_space": server.active_space,
                    "setup": dict(server.setup_state), "mcp_status": mcp.POOL.status()}
        if path == "/api/hardware":
            return hardware()
        if path == "/api/settings":
            return load_settings()
        if path == "/api/blueprints":
            return {"blueprints": load_blueprints()}
        if path == "/api/runtime/log":
            log = DATA / "runtime.log"
            if not log.exists():
                return {"text": ""}
            with log.open("rb") as stream:
                stream.seek(max(0, log.stat().st_size - 16000))
                return {"text": stream.read().decode("utf-8", "replace")}
        if path == "/api/mcp":
            return mcp.load()
        if path == "/api/mcp/servers":
            return {"servers": list(mcp.load()["mcpServers"])}
        if path == "/api/mcp/status":
            return {"servers": mcp.POOL.status()}
        raise FileNotFoundError("Page not found.")

    def post(self, path, values):
        if path == "/api/modal/connect":
            config = modal_inference(load_settings())
            ids = model_ids(config)
            if config["model"] not in ids:
                raise ValueError("The Modal worker did not list the configured model ID.")
            return {"models": ids}
        server = self.server
        if path.startswith("/api/studio/"):
            if path == "/api/studio/cancel":
                if server.cancel_studio:
                    server.cancel_studio.set()
                return {"cancelled": True}
            if path == "/api/studio/approve":
                with server.live_changed:
                    pending = server.pending_approval
                    if not pending:
                        raise ValueError("No pending tool approval request.")
                    req_id = values.get("id")
                    if req_id and req_id != pending["id"]:
                        raise ValueError("Approval request already expired.")
                    approved = bool(values.get("approved"))
                    pending["decision"]["approved"] = approved
                    pending["event"].set()
                    return {"approved": approved, "id": pending["id"]}
            return self.studio_post(path.removeprefix("/api/studio/"), values)
        if path == "/api/setup":
            return server.start_setup(values)
        if path == "/api/setup/rag":
            return server.start_setup(values, rag_only=True)
        if path == "/api/setup/attachments":
            return server.start_setup(values, attachments_only=True)
        if path in {"/api/settings", "/api/runtime/start", "/api/runtime/stop", "/api/runtime/download"}:
            if server.setup_state["status"] == "running":
                raise ValueError("Wait for setup to finish before changing the runtime.")
        if path == "/api/settings":
            with server.lock:
                return save_settings(values)
        if path == "/api/blueprints":
            action_name = values.get("action", "save")
            if action_name == "delete":
                return {"blueprints": delete_blueprint(values.get("id"))}
            if action_name == "apply":
                bp_id = values.get("id")
                target = next((bp for bp in load_blueprints() if bp["id"] == bp_id), None)
                if not target:
                    raise FileNotFoundError("Blueprint not found.")
                with server.lock:
                    merged = {**load_settings(), **target["settings"]}
                    saved = save_settings(merged)
                return {"settings": saved, "blueprints": load_blueprints()}
            return {"blueprints": save_blueprint(values.get("blueprint", values))}
        if path == "/api/runtime/connect":
            config = load_settings()
            models = model_ids(config)
            if models and not config["onboarded"] and server.setup_state["status"] != "running":
                config["onboarded"] = True
                save_settings(config)
            return {"models": models, "onboarded": config["onboarded"]}
        if path == "/api/runtime/probe":
            config = load_settings()
            models = model_ids(config)
            info = {"models": models, "n_ctx": None, "modalities": {}}
            try:
                props = engine_api(config["endpoint"].removesuffix("/v1") + "/props", timeout=3)
                info["n_ctx"] = (props.get("default_generation_settings") or {}).get("n_ctx")
                info["modalities"] = props.get("modalities") or {}
            except (ValueError, OSError):
                pass
            return info
        if path == "/api/runtime/command":
            return {"command": powershell_command(runtime_args(load_settings()))}
        if path == "/api/runtime/start":
            return server.runtime.start(load_settings())
        if path == "/api/runtime/stop":
            return server.runtime.stop()
        if path == "/api/runtime/download":
            return server.runtime.begin_download(values.get("model"))
        if path == "/api/runtime/download-custom":
            return server.runtime.begin_custom_download(values.get("repo"), values.get("filename"))
        if path == "/api/runtime/autotune":
            with server.lock:
                if server.is_busy():
                    raise ValueError("Wait for active runs or conversations to finish before auto-tuning.")
                was_managed = server.runtime.snapshot()["managed"]
                if was_managed:
                    server.runtime.stop()
                    time.sleep(0.6)
                result = autotune_hardware(load_settings())
                restarted = False
                if was_managed:
                    server.runtime.start(result["settings"])
                    restarted = True
                return {**result, "restarted": restarted, "runtime": server.runtime.snapshot()}
        if path == "/api/mcp":
            with server.lock:
                return mcp.save(values)
        if path == "/api/mcp/tools":
            return {"tools": mcp.tools(values.get("server"))}
        if path == "/api/mcp/call":
            return mcp.invoke(values.get("server"), values.get("tool"), values.get("arguments"))
        raise FileNotFoundError("Action not found.")

    def studio_post(self, action, values):
        server = self.server
        store = server.studio
        space = values.get("space")
        if action == "create":
            return store.create(values.get("kind"), values.get("title"))
        if not isinstance(space, str):
            raise ValueError("Choose a conversation or workspace.")
        if action == "turn":
            return server.start_conversation(space, values.get("message"), controls=values.get("controls"))
        if action == "pick-folder":
            from .folder_picker import choose_folder
            store.get(space)
            folder = choose_folder()
            if not folder:
                return {"cancelled": True}
            with server.lock:
                if server.active_space == space:
                    raise ValueError("Wait for this conversation before attaching a folder.")
                return store.mount(space, folder)
        with server.lock:
            store.get(space)
            if server.active_space == space:
                raise ValueError("Wait for this conversation before changing its sources or settings.")
            if action == "update":
                return store.update(space, values)
            if action == "branch":
                store.choose_branch(space, values.get("message"), values.get("index"))
                return {"ok": True}
            if action == "upload":
                return store.upload(space, values.get("name"), library.attachment_bytes(values.get("data")))
            if action == "mount":
                return store.mount(space, values.get("folder"))
            if action == "detach":
                store.detach(space, values.get("id"))
            elif action == "note":
                imp = values.get("importance", 3)
                try:
                    imp = max(1, min(5, int(imp)))
                except (TypeError, ValueError):
                    imp = 3
                return {"id": store.note(
                    space, values.get("kind"), values.get("content"),
                    pinned=bool(values.get("pinned")), tags=values.get("tags", ""), importance=imp,
                )}
            elif action == "message-delete":
                store.delete_message(space, values.get("id"))
            elif action == "message-truncate":
                return store.truncate_from(space, values.get("id"))
            elif action == "note-review":
                store.review_note(space, values.get("id"), values.get("action"), values.get("content"), values.get("tags"))
            elif action == "note-consolidate":
                return store.consolidate_notes(space)
            elif action == "compact":
                return studio.Session(store, store.get(space), load_settings()).compact()
            elif action == "routine":
                return {"id": store.routine(space, values.get("goal"), values.get("minutes"))}
            elif action == "routine-state":
                store.set_routine(space, values.get("id"), values.get("action"))
            elif action == "routine-run":
                if server.is_busy() or server.setup_state["status"] == "running":
                    raise ValueError("Wait for the active model task to finish.")
                config = load_settings()
                job_id = studio_text(values.get("id"), "Routine ID", 32)
                row = store.claim(space, job_id)
                if not row:
                    raise FileNotFoundError("Routine not found.")
                return server.start_conversation(space, row["goal"], config, row["id"])
            else:
                raise FileNotFoundError("Unknown studio action.")
        return {"ok": True}
