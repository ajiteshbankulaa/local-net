from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from zipfile import ZipFile
import json
import os
import shutil
import sys
import threading
import unittest

from harness import app, config as cfg_mod, engine, retrieval, setup
from harness.config import settings


class ModalTests(unittest.TestCase):
    def test_modal_connection_requires_https_and_keeps_default_local(self):
        remote = "https://example--local-net-inference.modal.run/v1"
        for unsafe in (remote.replace("https:", "http:"), remote.replace(".modal.run", ".modal.run.example.org"),
                       remote + "?token=secret", remote.replace("https://", "https://user@")):
            with self.subTest(url=unsafe), self.assertRaises(ValueError):
                settings({"modal_endpoint": unsafe})
        config = settings({"modal_endpoint": remote, "model": "local-model"})
        self.assertEqual(config["endpoint"], "http://127.0.0.1:8080/v1")
        with patch.object(os, "environ", {}), patch.object(Path, "read_text", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(ValueError, "LOCALNET_MODAL_TOKEN"):
                cfg_mod.modal_inference(config)
        with patch.object(os, "environ", {"LOCALNET_MODAL_TOKEN": "wk-example.ws-example"}):
            routed = cfg_mod.modal_inference(config)
            with patch.object(engine, "api", return_value={"data": [{"id": routed["model"]}]}) as request:
                self.assertEqual(engine.model_ids(routed), ["qwen2.5-coder-7b"])
            request.assert_called_once_with(remote + "/models", key="wk-example.ws-example", timeout=120)
        self.assertEqual(config["model"], "local-model")
        self.assertLessEqual(routed["budget"] + routed["output"] + 128, routed["context"])


@unittest.skipUnless(shutil.which("git"), "Git is required")
class HarnessTests(unittest.TestCase):
    def test_hybrid_handoff_calls_modal_once_and_edits_locally(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            repo = engine.demo_repo(root)
            config = settings({
                "modal_planner_endpoint": "https://test-planner.modal.run/v1",
                "librarian": False, "candidates": 0, "refine": False,
            })
            task = {"repo": str(repo), "goal": "Clamp discount", "hybrid": True}
            requests = []

            def respond(url, payload=None, key="", timeout=10):
                requests.append((url, payload))
                if payload is None:
                    return {"data": [{"id": "fixture-local"}]}
                if url.startswith("https://"):
                    content = json.dumps({
                        "hypothesis": "Bound the discount.", "invariants": ["Keep cent rounding"],
                        "edit_plan": ["Clamp percent in pricing.py"],
                    })
                else:
                    self.assertIn("Clamp percent in pricing.py", str(payload["messages"]))
                    content = (
                        "FILE: pricing.py\n<<<<<<< SEARCH\n    return round(amount * (1 - percent / 100), 2)\n"
                        "=======\n    return round(amount * (1 - min(100, max(0, percent)) / 100), 2)\n>>>>>>> REPLACE"
                    )
                return {"choices": [{"message": {"content": content}}]}

            with patch.object(app, "RUNS", root / "runs"), patch.object(retrieval, "DATA", root / "data"), \
                    patch.object(engine, "api", side_effect=respond), patch.object(cfg_mod, "model_key", return_value="fixture"):
                run = app.prepare_run(task, config)
                run.execute()
            self.assertEqual(run.state["status"], "unverified", run.state["events"])
            cloud = [payload for url, payload in requests if url.startswith("https://")]
            self.assertEqual([payload["model"] for payload in cloud], ["qwen2.5-coder-14b"])
            self.assertEqual(requests[-1][1]["model"], "fixture-local")

    def test_openai_workflow_applies_only_to_clean_checkout(self):
        diff = (
            "FILE: pricing.py\n<<<<<<< SEARCH\n    return round(amount * (1 - percent / 100), 2)\n"
            "=======\n    return round(amount * (1 - min(100, max(0, percent)) / 100), 2)\n>>>>>>> REPLACE"
        )
        requests = []

        class Model(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def respond(self, data):
                body = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self.respond({"data": [{"id": "fixture-model"}]})

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append(payload)
                format_ = payload.get("response_format")
                content = diff
                if format_:
                    fields = format_["json_schema"]["schema"]["properties"]
                    content = json.dumps({key: [] if value["type"] == "array" else "Check percentage bounds."
                                          for key, value in fields.items()})
                self.respond({"choices": [{"finish_reason": "stop", "message": {"content": content}}]})

        with TemporaryDirectory() as directory, ThreadingHTTPServer(("127.0.0.1", 0), Model) as server:
            root = Path(directory)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                config = settings({"grammar": True, "endpoint": f"http://127.0.0.1:{server.server_port}/v1"})
                repo = engine.demo_repo(root)
                task = {"repo": str(repo), "goal": "Clamp discount percent", "targets": ["pricing.py"],
                        "checks": [[sys.executable, "-m", "unittest", "-q"]]}
                with patch.object(app, "RUNS", root / "runs"), patch.object(retrieval, "DATA", root / "data"):
                    first = app.prepare_run(task, config)
                    first.execute()
                    self.assertEqual(first.state["status"], "applied", first.state["events"])
                    source = (repo / "pricing.py").read_text()
                    self.assertIn("min(100, max(0, percent))", source)
                    second = app.prepare_run(task, config)
                    second.execute()
                    self.assertEqual(second.state["status"], "passed")
                    self.assertIn("tracked changes", second.state["events"][-2]["message"])
                    self.assertEqual((repo / "pricing.py").read_text(), source)
                    self.assertTrue(second.directory.joinpath("change.patch").is_file())
                self.assertGreaterEqual(len(requests), 6)
                self.assertTrue(all(len(request["messages"]) == 2 for request in requests))
            finally:
                server.shutdown()
                worker.join()

    def test_fuzzy_patch_tiers_and_reindent(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            repo = engine.demo_repo(root)
            (repo / "nested.py").write_text(
                "class Calc:\n    def compute(self, x):\n        if x < 0:\n            return 0\n        return x * 2\n",
                encoding="utf-8",
            )
            engine.git(repo, "add", "nested.py")
            engine.git(repo, "-c", "user.name=Test", "-c", "user.email=test@localhost",
                       "-c", "commit.gpgsign=false", "commit", "-qm", "Add nested")
            # Tier 3: dedented SEARCH block matching indented body
            patch = (
                "FILE: nested.py\n"
                "<<<<<<< SEARCH\n"
                "if x < 0:\n"
                "    return 0\n"
                "return x * 2\n"
                "=======\n"
                "if x <= 0:\n"
                "    return 0\n"
                "return x * 3\n"
                ">>>>>>> REPLACE"
            )
            diff = engine.apply_blocks(repo, patch, ["nested.py"]).decode("utf-8")
            self.assertIn("        if x <= 0:", diff)
            self.assertIn("            return 0", diff)
            self.assertIn("        return x * 3", diff)

    def test_worktree_links_preserve_parent_deps(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            repo = engine.demo_repo(root)
            venv_dir = repo / ".venv" / "Scripts"
            venv_dir.mkdir(parents=True)
            marker = venv_dir / "marker.txt"
            marker.write_text("keep-me", encoding="utf-8")
            head = engine.git_text(repo, "rev-parse", "HEAD")
            wt = root / "wt-test"
            with engine.worktree(repo, head, wt, lambda *_: None, link_deps=True) as work:
                self.assertTrue((work / ".venv" / "Scripts" / "marker.txt").is_file())
            self.assertFalse(wt.exists())
            self.assertTrue(marker.is_file())
            self.assertEqual(marker.read_text(encoding="utf-8"), "keep-me")

    def test_worktree_react_loop_and_cancellation(self):
        calls = []

        class ReactModel(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def respond(self, data):
                body = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self.respond({"data": [{"id": "react-model"}]})

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append(payload["messages"][-1]["content"])
                if len(calls) == 1:
                    content = 'TOOL {"name":"read_file","arguments":{"path":"pricing.py","start":1,"end":10}}'
                else:
                    content = (
                        "FILE: pricing.py\n<<<<<<< SEARCH\n"
                        "    return round(amount * (1 - percent / 100), 2)\n"
                        "=======\n"
                        "    return round(amount * (1 - min(100, max(0, percent)) / 100), 2)\n"
                        ">>>>>>> REPLACE"
                    )
                self.respond({"choices": [{"finish_reason": "stop", "message": {"content": content}}]})

        with TemporaryDirectory() as directory, ThreadingHTTPServer(("127.0.0.1", 0), ReactModel) as server:
            root = Path(directory)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                repo = engine.demo_repo(root)
                config = settings({
                    "endpoint": f"http://127.0.0.1:{server.server_port}/v1",
                    "librarian": False, "diagnose": False, "coder_tool_steps": 2,
                })
                task = {"repo": str(repo), "goal": "Clamp discount", "targets": ["pricing.py"],
                        "checks": [[sys.executable, "-m", "unittest", "-q"]]}
                with patch.object(app, "RUNS", root / "runs"), patch.object(retrieval, "DATA", root / "data"):
                    run = app.prepare_run(task, config)
                    run.execute()
                    self.assertEqual(run.state["status"], "applied")
                    self.assertIn("1: def discount", calls[1])
                    self.assertTrue(run.state["allocation"]["context"] == 4096)

                    cancel = threading.Event()
                    cancel.set()
                    cancelled = app.prepare_run(task, config, cancel_event=cancel)
                    cancelled.execute()
                    self.assertEqual(cancelled.state["status"], "cancelled")
            finally:
                server.shutdown()
                worker.join()

    def test_blueprints_round_trip(self):
        with TemporaryDirectory() as directory:
            with patch.object(cfg_mod, "DATA", Path(directory)):
                initial = cfg_mod.load_blueprints()
                self.assertGreaterEqual(len(initial), 4)
                updated = cfg_mod.save_blueprint({
                    "id": "custom-bp", "name": "Custom BP", "description": "Test",
                    "settings": {"profile": "fast"},
                })
                self.assertTrue(any(b["id"] == "custom-bp" for b in updated))
                after_del = cfg_mod.delete_blueprint("custom-bp")
                self.assertFalse(any(b["id"] == "custom-bp" for b in after_del))

    def test_autotune_respects_free_vram_and_prevents_wddm_thrashing(self):
        from harness import runtime as rt_mod
        with TemporaryDirectory() as directory:
            gguf = Path(directory) / "qwen-3b-q4.gguf"
            gguf.write_bytes(b"0" * 1024)
            base = settings({
                "gguf": str(gguf),
                "llama": "llama-server.exe",
                "layers": 99,
                "context": 8192,
                "spec_decoding": "none",
            })
            # Simulate tight free VRAM (e.g., 343 MiB free out of 4096 MiB total) -> must fall back to CPU layers=0
            tight_hw = {"cpu_threads": 12, "ram_gib": 32.0, "gpus": [{"name": "RTX 3050 Laptop", "total_mib": 4096, "used_mib": 3753, "free_mib": 343}]}
            with patch.object(rt_mod, "hardware", return_value=tight_hw), \
                 patch.object(rt_mod, "save_settings", side_effect=lambda s: s):
                tight_res = rt_mod.autotune_hardware(base)
            self.assertEqual(tight_res["settings"]["layers"], 0)
            self.assertEqual(tight_res["settings"]["flash"], "off")
            self.assertEqual(tight_res["settings"]["spec_decoding"], "ngram-cache")
            self.assertIn("CPU-only", tight_res["summary"])

            # Simulate roomy GPU VRAM -> should offload GPU layers cleanly
            roomy_hw = {"cpu_threads": 16, "ram_gib": 32.0, "gpus": [{"name": "RTX 4070", "total_mib": 8192, "used_mib": 400, "free_mib": 7792}]}
            with patch.object(rt_mod, "hardware", return_value=roomy_hw), \
                 patch.object(rt_mod, "save_settings", side_effect=lambda s: s):
                roomy_res = rt_mod.autotune_hardware(base)
            self.assertGreater(roomy_res["settings"]["layers"], 0)
            self.assertEqual(roomy_res["settings"]["flash"], "on")
            self.assertEqual(roomy_res["settings"]["cache"], "q8_0")

    def test_runtime_args_and_resolve_profile_emit_sota_flags(self):
        cfg = settings({
            "llama": "llama-server.exe",
            "gguf": "model.gguf",
            "profile": "deep",
            "context": 4096,
            "budget": 1000,
            "parallel_slots": 2,
            "spec_decoding": "ngram-cache",
            "thinking_mode": "on",
            "thinking_budget": 256,
            "model_profiles": [{"id": "large", "name": "Large 16K", "context": 16384}],
        })
        prof = cfg_mod.resolve_profile(cfg, "large")
        self.assertEqual(prof["context"], 16384)
        self.assertGreater(prof["budget"], 1000)
        args = cfg_mod.runtime_args(cfg)
        for flag in ("--jinja", "--reasoning-format", "deepseek", "--kv-unified", "--cache-reuse", "--cache-idle-slots", "--spec-type", "ngram-cache"):
            self.assertIn(flag, args)


class SetupTests(unittest.TestCase):
    def test_archive_extracts_only_runtime_files_to_target_folder(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "runtime"
            folder.mkdir()
            archive = root / "download.zip"
            with ZipFile(archive, "w") as output:
                output.writestr("release/llama-server.exe", b"executable fixture")
                output.writestr("release/ggml.dll", b"library fixture")
                output.writestr("release/README.txt", b"metadata fixture")
            setup.unpack_archive(archive, folder)
            self.assertEqual({file.name for file in folder.iterdir()}, {"llama-server.exe", "ggml.dll"})

    @unittest.skipUnless(sys.platform == "win32", "Guided installation targets Windows")
    def test_guided_setup_saves_choices_and_connects(self):
        runtime = Mock()
        runtime.snapshot.side_effect = [{"managed": False}, {"managed": True}]
        with patch.object(setup, "install_runtime", return_value=Path("llama-server.exe")), \
             patch.object(setup, "download_model", return_value=Path("model.gguf")), \
             patch.object(setup, "install_packages") as install_rag, \
             patch.object(setup, "port_for_setup", return_value=8080), \
             patch.object(setup, "load_settings", return_value=settings({})), \
             patch.object(setup, "save_settings") as save, \
             patch.object(setup, "model_ids", return_value=["local-model"]):
            setup.install({"backend": "cpu", "model": "qwen25", "rag": True, "auto_start": True},
                          runtime, Mock())
        install_rag.assert_called_once()
        runtime.start.assert_called_once()
        result = save.call_args.args[0]
        self.assertTrue(result["onboarded"])
        self.assertTrue(result["auto_start"])
        self.assertEqual(result["layers"], 0)
        self.assertEqual(result["embedding"], "BAAI/bge-small-en-v1.5")


if __name__ == "__main__":
    unittest.main()
