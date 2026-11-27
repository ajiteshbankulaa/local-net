from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

from harness import engine, mcp, retrieval
from harness.config import settings
from harness.library import extract, mounted_file
from harness.studio import Session, calculator
from harness.studio_store import StudioStore


class StudioTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.store = StudioStore(self.root / "studio")

    def test_hybrid_turn_hands_one_plan_to_local_model(self):
        space = self.store.create("project", "Release")
        planner = {
            **settings({}), "endpoint": "https://planner.modal.run/v1",
            "model": "qwen2.5-coder-14b", "inference_backend": "modal",
        }
        config = {**settings({"model": "local"}), "planner": planner}
        responses = [
            {"choices": [{"message": {"content": "Check the changelog first."}}]},
            {"choices": [{"message": {"content": "Here is the release summary."}}]},
        ]
        with patch("harness.studio.model_ids", return_value=["local"]), \
                patch("harness.studio.api", side_effect=responses) as model:
            answer, _ = Session(self.store, space, config).reply("Summarize the release.")
        self.assertEqual(answer, "Here is the release summary.")
        self.assertEqual([call.args[1]["model"] for call in model.call_args_list],
                         ["qwen2.5-coder-14b", "local"])
        self.assertIn("Check the changelog first.", str(model.call_args.args[1]["messages"]))

    def test_project_attachment_and_artifact_round_trip(self):
        space = self.store.create("project", "Notes")
        self.store.upload(space["id"], "meeting.md", b"Launch target: November 30. Owner: Morgan.")
        self.store.append(space["id"], "user", "Make a launch report.")
        replies = [
            {"choices": [{"message": {"content": 'TOOL {"name":"write","arguments":{"name":"summary.md","content":"Launch: November 30"}}'}}]},
            {"choices": [{"message": {"content": "Created the launch summary."}}]},
        ]
        with patch("harness.studio.api", side_effect=replies) as call:
            answer, details = Session(self.store, space, settings({"model": "fixture"})).reply("Make a launch report.")
        self.assertIn("launch summary", answer)
        first, second = [request.args[1]["messages"][-1]["content"] for request in call.call_args_list]
        self.assertIn("[meeting.md]", first)
        self.assertIn("Created downloadable file", second)
        artifact = self.store.source(details["artifacts"][0]["id"])
        self.assertEqual(Path(artifact["location"]).read_text(), "Launch: November 30")

    def test_memory_is_scoped_and_proposals_require_review(self):
        agent = self.store.create("agent", "Planner")
        other = self.store.create("agent", "Other")
        note = self.store.note(agent["id"], "preference", "Prefer concise weekly updates.", "proposed")
        self.store.append(agent["id"], "user", "The quarterly launch calendar is November 30.")
        self.store.append(agent["id"], "assistant", "Noted.")
        self.store.update(agent["id"], {"recent": 0})
        self.store.append(agent["id"], "user", "Review the quarterly launch calendar.")
        reply = {"choices": [{"message": {"content": "The date is November 30."}}]}
        with patch("harness.studio.api", return_value=reply) as call:
            session = Session(self.store, self.store.get(agent["id"]), settings({"model": "fixture"}))
            session.reply("Review the quarterly launch calendar.")
            prompt = call.call_args.args[1]["messages"][-1]["content"]
            self.assertIn("November 30", prompt)
            self.assertNotIn("concise weekly", prompt)
            self.store.review_note(agent["id"], note, "keep")
            session.reply("Review the quarterly launch calendar.")
            self.assertIn("concise weekly", call.call_args.args[1]["messages"][-1]["content"])
        self.assertEqual(self.store.notes(other["id"]), [])

    def test_routine_claim_finishes_and_respects_pause(self):
        agent = self.store.create("agent", "Planner")
        job = self.store.routine(agent["id"], "Summarize deadlines.", 5)
        self.assertIsNone(self.store.claim())
        self.assertEqual(self.store.claim(agent["id"], job)["goal"], "Summarize deadlines.")
        self.store.finish(job, "completed")
        self.assertEqual(self.store.routines(agent["id"])[0]["status"], "completed")
        self.store.set_routine(agent["id"], job, "pause")
        self.assertFalse(self.store.routines(agent["id"])[0]["enabled"])

    def test_mount_and_calculator_reject_out_of_scope_input(self):
        source = self.root / "folder"
        source.mkdir()
        (source / "notes.txt").write_text("One note.")
        self.assertEqual(mounted_file(str(source), "notes.txt").read_text(), "One note.")
        with self.assertRaises(ValueError):
            mounted_file(str(source), "../outside.txt")
        self.assertEqual(calculator("(12+4)/2"), "8.0")
        with self.assertRaises(ValueError):
            calculator("open('other.txt')")

    def test_pdf_retains_page_label(self):
        try:
            from pypdf import PdfWriter
            from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
        except ImportError:
            self.skipTest("PDF parser is optional.")
        writer = PdfWriter()
        page = writer.add_blank_page(width=360, height=360)
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 30 300 Td (Local Net test page) Tj ET")
        page[NameObject("/Contents")] = writer._add_object(stream)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        path = self.root / "attachment.pdf"
        writer.write(path)
        self.assertEqual(extract(path, path.name), [("p. 1", "Local Net test page")])

    def test_direct_tools_work_without_an_inference_server(self):
        chat = self.store.create("chat", "Scratch")
        with patch("harness.studio.api") as call:
            answer, details = Session(self.store, chat, settings({})).reply("/calc 6 * 7")
        call.assert_not_called()
        self.assertEqual(answer, "42")
        self.assertEqual(details["tools"][0]["name"], "calculator")

    def test_mcp_pool_persistent_reuse_and_auto_tool(self):
        pool = mcp.MCPPool()
        self.addCleanup(pool.close_all)
        cfg_file = self.root / "mcp.json"
        with patch.object(mcp, "CONFIG", cfg_file), patch.object(mcp, "DATA", self.root), patch.object(mcp, "POOL", pool):
            mcp.save({
                "mcpServers": {
                    "example": {
                        "command": sys.executable,
                        "args": ["-m", "harness.example_mcp"],
                        "policy": "auto",
                        "scopes": ["project"],
                    }
                }
            })
            tools = pool.tools("example")
            self.assertEqual(tools[0]["name"], "project_note")
            first_pid = pool.entries["example"]["proc"].pid
            r1 = pool.invoke("example", "project_note", {"topic": "pricing"})
            r2 = pool.invoke("example", "project_note", {"topic": "bounds"})
            self.assertEqual(pool.entries["example"]["proc"].pid, first_pid)
            self.assertIn("cents", r1["content"][0]["text"])
            self.assertIn("cents", r2["content"][0]["text"])
            status = pool.status()
            self.assertTrue(status[0]["connected"])

            proj = self.store.create("project", "MCP Project")
            self.store.append(proj["id"], "user", "Check MCP project note.")
            replies = [
                {"choices": [{"message": {"content": 'TOOL {"name":"mcp","arguments":{"server":"example","tool":"project_note","arguments":{"topic":"pricing"}}}'}}]},
                {"choices": [{"message": {"content": "Preserve rounding to cents."}}]},
            ]
            with patch("harness.studio.api", side_effect=replies):
                ans, details = Session(self.store, proj, settings({"model": "fixture"})).reply("Check MCP project note.")
            self.assertIn("rounding", ans)
            self.assertIn("allocation", details)
            self.assertEqual(details["allocation"]["context"], 4096)

    @unittest.skipUnless(shutil.which("git"), "Git is required")
    def test_studio_repo_map_and_memory_bridge(self):
        repo = engine.demo_repo(self.root)
        proj = self.store.create("project", "Repo Bridge")
        self.store.mount(proj["id"], str(repo))
        self.store.note(proj["id"], "fact", "Always preserve 2-decimal cent rounding.")
        self.assertEqual(self.store.repo_notes(str(repo)), ["fact: Always preserve 2-decimal cent rounding."])
        self.store.promote_repo_note(str(repo), "Verified discount bounds [0, 100].", state="proposed")
        notes = self.store.notes(proj["id"])
        self.assertTrue(any(n["state"] == "proposed" and "Verified discount bounds" in n["content"] for n in notes))

        with patch.object(retrieval, "DATA", self.root / "data"):
            session = Session(self.store, proj, settings({"model": "fixture"}))
            mapped = session.execute_tool("repo_map", {"query": "discount"})
        self.assertIn("pricing.py", mapped)

    def test_subagent_orchestration_and_context_compaction_and_pinned_memory(self):
        space = self.store.create("agent", "Orchestrator")
        n1 = self.store.note(space["id"], "fact", "Always answer in bullet points.", pinned=True, tags="style, format")
        self.store.note(space["id"], "fact", "  always answer in bullet points.  ", tags="dup")
        cons = self.store.consolidate_notes(space["id"])
        self.assertEqual(cons["removed"], 1)
        self.assertEqual(self.store.notes(space["id"])[0]["id"], n1)
        self.assertEqual(self.store.notes(space["id"])[0]["pinned"], 1)

        for i in range(6):
            self.store.append(space["id"], "user", f"Older topic {i}: discussing architecture decision {i}.")
            self.store.append(space["id"], "assistant", f"Recorded architecture decision {i}.")

        comp_reply = {"choices": [{"message": {"content": "- Key decision: use SQLite + FTS5."}}]}
        with patch("harness.studio.api", return_value=comp_reply):
            res = Session(self.store, self.store.get(space["id"]), settings({"model": "fixture"})).compact()
        self.assertGreater(res["compacted"], 0)
        self.assertIn("SQLite", res["summary"])

        # Subagent orchestration round-trip
        self.store.append(space["id"], "user", "Delegate research to a specialist.")
        replies = [
            {"choices": [{"message": {"content": 'TOOL {"name":"subagent","arguments":{"role":"Researcher","task":"Compare SQLite and DuckDB"}}'}}]},
            {"choices": [{"message": {"content": "SQLite excels at OLTP; DuckDB excels at OLAP."}}]},
            {"choices": [{"message": {"content": "Final synthesis: use SQLite for app state."}}]},
        ]
        with patch("harness.studio.api", side_effect=replies) as call:
            ans, details = Session(self.store, self.store.get(space["id"]), settings({"model": "fixture"})).reply("Delegate research to a specialist.")
        self.assertIn("Final synthesis", ans)
        self.assertEqual(len(details["subagents"]), 1)
        self.assertEqual(details["subagents"][0]["role"], "Researcher")
        self.assertIn("[PINNED]", call.call_args_list[0].args[1]["messages"][-1]["content"])
        self.assertIn("Compacted conversation summary", call.call_args_list[0].args[1]["messages"][-1]["content"])

    def test_thinking_controls_message_delete_truncate_and_ask_approval(self):
        space = self.store.create("chat", "SOTA Controls")
        self.store.append(space["id"], "user", "First turn")
        self.store.append(space["id"], "assistant", "First reply")
        self.store.append(space["id"], "user", "Second turn")
        m1, m2, m3 = [m["id"] for m in self.store.messages(space["id"])]
        self.store.delete_message(space["id"], m2)
        msgs = self.store.messages(space["id"])
        self.assertEqual([m["id"] for m in msgs], [m1, m3])
        trunc = self.store.truncate_from(space["id"], m3)
        self.assertEqual(trunc["id"], m3)
        self.assertEqual([m["id"] for m in self.store.messages(space["id"])], [m1])

        # Thinking steer + budget + Hebbian importance scoring
        n_high = self.store.note(space["id"], "fact", "Critical architecture invariant.", importance=5, tags="invariant")
        self.store.note(space["id"], "fact", "Trivial note.", importance=1)
        high_note = next(n for n in self.store.notes(space["id"]) if n["id"] == n_high)
        self.assertEqual(high_note["importance"], 5)

        self.store.append(space["id"], "user", "Analyze architecture invariant carefully.")
        cfg = settings({
            "model": "fixture",
            "thinking_mode": "on",
            "thinking_budget": 256,
            "thinking_steer": "Check edge cases first.",
        })
        replies = [{"choices": [{"message": {"content": "Verified.", "reasoning_content": "Edge case 1..."}}]}]
        telemetry = []
        with patch("harness.studio.api", side_effect=replies) as call:
            ans, details = Session(self.store, self.store.get(space["id"]), cfg).reply(
                "Analyze architecture invariant carefully.",
                telemetry_cb=lambda **kw: telemetry.append(kw),
            )
        self.assertEqual(ans, "Verified.")
        self.assertEqual(details.get("reasoning"), "Edge case 1...")
        sent_payload = call.call_args_list[0].args[1]
        self.assertEqual(sent_payload.get("reasoning_budget"), 256)
        self.assertIn("Reasoning steering", sent_payload["messages"][0]["content"])
        updated_high = next(n for n in self.store.notes(space["id"]) if n["id"] == n_high)
        self.assertGreater(updated_high["hits"], 0)

        # HITL ask policy approval gate (in agent space where MCP policy is 'ask')
        mcp_space = self.store.create("agent", "MCP Ask")
        with patch("harness.mcp.load", return_value={"mcpServers": {"fs": {"policy": "ask", "scopes": ["agent"]}}}), \
             patch("harness.mcp.POOL.auto_tools", return_value=[]), \
             patch("harness.mcp.POOL.tools", return_value=[{"name": "write_file", "description": "Write file"}]), \
             patch("harness.mcp.invoke") as inv:
            session = Session(self.store, mcp_space, cfg)
            session.approval_cb = lambda srv, tool, args: False
            with self.assertRaisesRegex(ValueError, "declined"):
                session.execute_tool("mcp", {"server": "fs", "tool": "write_file", "arguments": {"path": "x"}})
        inv.assert_not_called()


if __name__ == "__main__":
    unittest.main()
