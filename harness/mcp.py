from contextlib import contextmanager
from pathlib import Path
import atexit
import hashlib
import json
import os
import queue
import re
import subprocess
import threading
import time

from .config import DATA, ROOT
from .files import atomic_json
from .runtime import HIDDEN


CONFIG = DATA / "mcp.json"
PROTOCOL = "2025-11-25"
POLICIES = {"manual", "auto", "ask"}
SCOPES = {"chat", "project", "agent", "coding"}


def load():
    return json.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.exists() else {"mcpServers": {}}


def save(value):
    servers = value.get("mcpServers") if isinstance(value, dict) else None
    if not isinstance(servers, dict) or len(servers) > 25:
        raise ValueError("Provide an mcpServers object with up to 25 stdio servers.")
    for name, spec in servers.items():
        if (not re.fullmatch(r"[\w.-]{1,60}", name) or not isinstance(spec, dict)
                or not isinstance(spec.get("command"), str) or not spec["command"]
                or "url" in spec):
            raise ValueError("Each MCP server needs a simple name and a stdio command.")
        command_parts = spec.get("args", [])
        if not isinstance(command_parts, list) or any(not isinstance(arg, str) for arg in command_parts):
            raise ValueError(f"{name} args must be an array of strings.")
        env = spec.get("env", {})
        if not isinstance(env, dict) or any(not isinstance(item, str) for item in env.values()):
            raise ValueError(f"{name} env must contain string values.")
        if not isinstance(spec.get("cwd", ""), str):
            raise ValueError(f"{name} cwd must be a path string.")
        policy = spec.get("policy", "manual")
        if policy not in POLICIES:
            raise ValueError(f"{name} policy must be manual, auto, or ask.")
        scopes = spec.get("scopes", sorted(SCOPES))
        if not isinstance(scopes, list) or any(not isinstance(s, str) or s not in SCOPES for s in scopes):
            raise ValueError(f"{name} scopes must be a list of chat, project, agent, coding.")
    DATA.mkdir(exist_ok=True)
    atomic_json(CONFIG, {"mcpServers": servers})
    POOL.sync()
    return load()


class Client:
    def __init__(self, proc):
        self.proc = proc
        self.messages = queue.Queue(maxsize=64)
        self.counter = 0
        self.closed = threading.Event()
        self.io_lock = threading.Lock()
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        try:
            while not self.closed.is_set():
                data = self.proc.stdout.readline(1024 * 1024 + 1)
                if not data or len(data) > 1024 * 1024:
                    break
                self.messages.put_nowait(json.loads(data))
        except (ValueError, OSError, queue.Full):
            pass
        finally:
            self.closed.set()

    def send(self, message):
        with self.io_lock:
            self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
            self.proc.stdin.flush()

    def call(self, method, params=None):
        with self.io_lock:
            self.counter += 1
            message_id = self.counter
            self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": message_id, "method": method, "params": params or {}}).encode() + b"\n")
            self.proc.stdin.flush()
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            try:
                message = self.messages.get(timeout=0.25)
            except queue.Empty:
                if self.closed.is_set():
                    raise ValueError("MCP process closed before replying. Check its command and arguments.")
                continue
            if not isinstance(message, dict):
                continue
            if message.get("method") and "id" in message:
                if message["method"] == "ping":
                    self.send({"id": message["id"], "result": {}})
                else:
                    self.send({"id": message["id"], "error": {"code": -32601, "message": "Method unavailable"}})
            elif message.get("id") == message_id:
                if "error" in message:
                    raise ValueError(str(message["error"].get("message", "MCP request failed"))[:300])
                return message["result"]
        raise ValueError(f"MCP {method} timed out.")


def _spawn(name):
    spec = load()["mcpServers"].get(name)
    if not spec:
        raise ValueError("Choose a configured MCP server.")
    base_env = {"path", "pathext", "systemroot", "comspec", "windir", "temp", "tmp",
                "home", "userprofile", "appdata", "localappdata", "lang"}
    env = {key: value for key, value in os.environ.items() if key.lower() in base_env}
    for key, value in spec.get("env", {}).items():
        match = re.fullmatch(r"\$\{env:([A-Za-z_][A-Za-z0-9_]*)\}", value)
        if match and match[1] not in os.environ:
            raise ValueError(f"Missing MCP environment variable {match[1]}.")
        env[key] = os.environ[match[1]] if match else value
    proc = subprocess.Popen(
        [spec["command"], *spec.get("args", [])], cwd=Path(spec.get("cwd") or ROOT).expanduser(),
        env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        creationflags=HIDDEN,
    )
    client = Client(proc)
    try:
        client.call("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                  "clientInfo": {"name": "Local Net", "version": "2.0.0"}})
        client.send({"method": "notifications/initialized"})
        return proc, client, spec
    except Exception:
        _terminate(proc, client)
        raise


def _terminate(proc, client):
    client.closed.set()
    for stream in (proc.stdin, proc.stdout):
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


@contextmanager
def connect(name):
    proc, client, _ = _spawn(name)
    try:
        yield client
    finally:
        _terminate(proc, client)


def _list_tools_from_client(client):
    result = []
    params = {}
    for _ in range(4):
        page = client.call("tools/list", params)
        result.extend(page.get("tools", []))
        if not page.get("nextCursor"):
            break
        params = {"cursor": page["nextCursor"]}
    return result[:100]


def _spec_digest(spec):
    return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()


class MCPPool:
    def __init__(self):
        self.lock = threading.RLock()
        self.entries = {}
        self.errors = {}

    def sync(self):
        servers = load().get("mcpServers", {})
        with self.lock:
            for name in list(self.entries):
                spec = servers.get(name)
                if not spec or self.entries[name]["digest"] != _spec_digest(spec):
                    self.close(name)
            for name in list(self.errors):
                if name not in servers:
                    self.errors.pop(name, None)

    def _ensure(self, name):
        servers = load().get("mcpServers", {})
        spec = servers.get(name)
        if not spec:
            raise ValueError("Choose a configured MCP server.")
        digest = _spec_digest(spec)
        with self.lock:
            entry = self.entries.get(name)
            if entry and entry["digest"] == digest and entry["proc"].poll() is None and not entry["client"].closed.is_set():
                entry["last_used"] = time.monotonic()
                return entry
            if entry:
                self.close(name)
        try:
            proc, client, _ = _spawn(name)
        except Exception as exc:
            with self.lock:
                self.errors[name] = str(exc)
            raise
        entry = {
            "digest": digest,
            "proc": proc,
            "client": client,
            "tools": None,
            "last_used": time.monotonic(),
        }
        with self.lock:
            self.entries[name] = entry
            self.errors.pop(name, None)
        return entry

    def tools(self, name, refresh=False):
        entry = self._ensure(name)
        if entry["tools"] is not None and not refresh:
            return list(entry["tools"])
        try:
            discovered = _list_tools_from_client(entry["client"])
        except Exception:
            self.close(name)
            entry = self._ensure(name)
            discovered = _list_tools_from_client(entry["client"])
        entry["tools"] = discovered
        return list(discovered)

    def invoke(self, server, tool, arguments):
        if not isinstance(arguments, dict) or not tool:
            raise ValueError("Provide an MCP tool name and a JSON object of arguments.")
        entry = self._ensure(server)
        try:
            return entry["client"].call("tools/call", {"name": tool, "arguments": arguments})
        except (ValueError, OSError):
            if entry["proc"].poll() is not None or entry["client"].closed.is_set():
                self.close(server)
                entry = self._ensure(server)
                return entry["client"].call("tools/call", {"name": tool, "arguments": arguments})
            raise

    def status(self):
        servers = load().get("mcpServers", {})
        result = []
        with self.lock:
            for name, spec in servers.items():
                entry = self.entries.get(name)
                alive = bool(entry and entry["proc"].poll() is None and not entry["client"].closed.is_set())
                cached_tools = list(entry["tools"]) if entry and entry["tools"] is not None else []
                result.append({
                    "name": name,
                    "connected": alive,
                    "status": "connected" if alive else ("error" if name in self.errors else "idle"),
                    "error": self.errors.get(name, ""),
                    "policy": spec.get("policy", "manual"),
                    "scopes": spec.get("scopes", sorted(SCOPES)),
                    "tool_count": len(cached_tools),
                    "tools": cached_tools,
                })
        return result

    def auto_tools(self, scope):
        servers = load().get("mcpServers", {})
        available = []
        for name, spec in servers.items():
            if spec.get("policy", "manual") != "auto":
                continue
            scopes = spec.get("scopes", sorted(SCOPES))
            if scope not in scopes:
                continue
            try:
                for tool in self.tools(name):
                    available.append((name, tool))
            except Exception:
                continue
        return available

    def close(self, name):
        with self.lock:
            entry = self.entries.pop(name, None)
        if entry:
            _terminate(entry["proc"], entry["client"])

    def close_all(self):
        with self.lock:
            names = list(self.entries)
        for name in names:
            self.close(name)


POOL = MCPPool()
atexit.register(POOL.close_all)


def tools(name):
    return POOL.tools(name)


def invoke(server, tool, arguments):
    return POOL.invoke(server, tool, arguments)
