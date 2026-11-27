"""Persistent scopes for chats, projects, and personal agents."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
import json
import sqlite3

from . import library
from .config import DATA
from .engine import now


KINDS = {"chat", "project", "agent"}


def text(value, label, limit, required=True):
    if not isinstance(value, str) or len(value) > limit or "\0" in value or (required and not value.strip()):
        raise ValueError(f"{label} must be {'1–' if required else 'up to '}{limit} characters.")
    return value.strip()


class StudioStore:
    def __init__(self, root=None):
        self.root = root or DATA / "studio"
        self.root.mkdir(parents=True, exist_ok=True)
        self.blobs = self.root / "files"
        self.blobs.mkdir(exist_ok=True)
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS spaces (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL,
                    instructions TEXT NOT NULL DEFAULT '', options TEXT NOT NULL DEFAULT '{}',
                    updated TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, space TEXT REFERENCES spaces(id) ON DELETE CASCADE,
                    role TEXT NOT NULL, content TEXT NOT NULL, created TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS sources (
                    id TEXT PRIMARY KEY, space TEXT REFERENCES spaces(id) ON DELETE CASCADE,
                    name TEXT NOT NULL, kind TEXT NOT NULL, location TEXT NOT NULL,
                    size INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS notes (
                    id TEXT PRIMARY KEY, space TEXT REFERENCES spaces(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL, content TEXT NOT NULL, state TEXT NOT NULL, created TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS routines (
                    id TEXT PRIMARY KEY, space TEXT REFERENCES spaces(id) ON DELETE CASCADE,
                    goal TEXT NOT NULL, minutes INTEGER NOT NULL, enabled INTEGER NOT NULL,
                    next_run TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'scheduled'
                );
                CREATE INDEX IF NOT EXISTS messages_space ON messages(space, id);
                CREATE INDEX IF NOT EXISTS sources_space ON sources(space);
                CREATE INDEX IF NOT EXISTS notes_space ON notes(space);
                CREATE INDEX IF NOT EXISTS routines_due ON routines(enabled, next_run);
            """)
            db.execute("UPDATE routines SET status='interrupted' WHERE status='running'")
            for stmt in (
                "ALTER TABLE spaces ADD COLUMN summary TEXT NOT NULL DEFAULT ''",
                "ALTER TABLE spaces ADD COLUMN compacted_before INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE notes ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE notes ADD COLUMN tags TEXT NOT NULL DEFAULT ''",
                "ALTER TABLE notes ADD COLUMN importance INTEGER NOT NULL DEFAULT 3",
                "ALTER TABLE notes ADD COLUMN hits INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE notes ADD COLUMN last_used TEXT NOT NULL DEFAULT ''",
            ):
                try:
                    db.execute(stmt)
                except sqlite3.OperationalError:
                    pass
            try:
                existing_index = db.execute("SELECT 1 FROM sqlite_master WHERE name='message_search'").fetchone()
                db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS message_search USING fts5(content, content='messages', content_rowid='id')")
                db.execute("""CREATE TRIGGER IF NOT EXISTS message_search_after_insert AFTER INSERT ON messages BEGIN
                    INSERT INTO message_search(rowid,content) VALUES(new.id,new.content);
                END""")
                db.execute("""CREATE TRIGGER IF NOT EXISTS message_search_after_update AFTER UPDATE OF content ON messages BEGIN
                    INSERT INTO message_search(message_search,rowid,content) VALUES('delete',old.id,old.content);
                    INSERT INTO message_search(rowid,content) VALUES(new.id,new.content);
                END""")
                db.execute("""CREATE TRIGGER IF NOT EXISTS message_search_after_delete AFTER DELETE ON messages BEGIN
                    INSERT INTO message_search(message_search,rowid,content) VALUES('delete',old.id,old.content);
                END""")
                if not existing_index:
                    db.execute("INSERT INTO message_search(message_search) VALUES('rebuild')")
                self.fts = True
            except sqlite3.OperationalError:
                self.fts = False

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.root / "studio.sqlite3", timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def get(self, space_id):
        with self.db() as db:
            row = db.execute("SELECT * FROM spaces WHERE id=?", (space_id,)).fetchone()
        if not row:
            raise FileNotFoundError("Conversation or workspace not found.")
        result = dict(row)
        result["options"] = json.loads(result["options"])
        return result

    def list(self):
        with self.db() as db:
            return [dict(row) for row in db.execute(
                "SELECT id,kind,title,updated FROM spaces ORDER BY updated DESC,rowid DESC LIMIT 150")]

    def create(self, kind, title):
        if not isinstance(kind, str) or kind not in KINDS:
            raise ValueError("Select Chat, Projects or Personal Agent.")
        title = text(title, "Name", 100)
        space_id = uuid4().hex
        with self.db() as db:
            db.execute("INSERT INTO spaces(id,kind,title,updated) VALUES (?,?,?,?)", (space_id, kind, title, now()))
        return self.get(space_id)

    def update(self, space_id, values):
        space = self.get(space_id)
        title = text(values.get("title", space["title"]), "Name", 100)
        instructions = text(values.get("instructions", space["instructions"]), "Instructions", 1800, False)
        options = dict(space["options"])
        for key, default in {"recent": 6, "memory": 460, "evidence": 720, "steps": 3}.items():
            limits = {"recent": (0, 16), "memory": (0, 3000), "evidence": (0, 5000), "steps": (0, 8)}
            value = values.get(key, options.get(key, default))
            lo, hi = limits[key]
            if type(value) is not int or not lo <= value <= hi:
                raise ValueError(f"{key} must be between {lo} and {hi}.")
            options[key] = value
        for key, default in {"recall": True, "vision": False, "learning": False, "auto_compact": True}.items():
            value = values.get(key, options.get(key, default))
            if type(value) is not bool:
                raise ValueError(f"{key} must be enabled or disabled.")
            options[key] = value
        strategy = values.get("strategy", options.get("strategy", "balanced"))
        if strategy not in ("compact", "balanced", "deep"):
            raise ValueError("Select a context strategy.")
        options["strategy"] = strategy
        options["model"] = text(values.get("model", options.get("model", "")), "Model ID", 180, False)
        options["model_profile"] = text(values.get("model_profile", options.get("model_profile", "")), "Model profile", 40, False)
        options["subagent_model_profile"] = text(values.get("subagent_model_profile", options.get("subagent_model_profile", "")), "Subagent model profile", 40, False)
        with self.db() as db:
            db.execute("UPDATE spaces SET title=?,instructions=?,options=?,updated=? WHERE id=?",
                       (title, instructions, json.dumps(options), now(), space_id))
        return self.get(space_id)

    def messages(self, space_id, limit=100):
        with self.db() as db:
            rows = db.execute("SELECT * FROM messages WHERE space=? ORDER BY id DESC LIMIT ?", (space_id, limit)).fetchall()
        return [{**dict(row), "details": json.loads(row["details"])} for row in reversed(rows)]

    def search_history(self, space_id, query, before):
        if not self.fts or not before:
            return []
        keywords = sorted(library.terms(query) - {
            "and", "the", "what", "with", "did", "you", "for", "from", "when", "that", "how"
        })[:24]
        if not keywords:
            return []
        expression = " OR ".join(f'"{word}"' for word in keywords)
        with self.db() as db:
            return [dict(row) for row in db.execute(
                """SELECT m.id,m.role,m.content FROM message_search s JOIN messages m ON m.id=s.rowid
                   WHERE message_search MATCH ? AND m.space=? AND m.id<?
                   AND m.role IN ('user','assistant') ORDER BY s.rank, m.id DESC LIMIT 12""",
                (expression, space_id, before),
            )]

    def append(self, space_id, role, content, details=None):
        stamp = now()
        with self.db() as db:
            db.execute("INSERT INTO messages(space,role,content,created,details) VALUES(?,?,?,?,?)",
                       (space_id, role, content, stamp, json.dumps(details or {}, ensure_ascii=False)))
            db.execute("UPDATE spaces SET updated=? WHERE id=?", (stamp, space_id))

    def sources(self, space_id):
        with self.db() as db:
            return [dict(row) for row in db.execute("SELECT * FROM sources WHERE space=? ORDER BY rowid", (space_id,))]

    def source(self, source_id):
        with self.db() as db:
            row = db.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone()
        if not row:
            raise FileNotFoundError("File not found.")
        return dict(row)

    def upload(self, space_id, name, data, kind="attachment"):
        self.get(space_id)
        suffix = library.suffix_of(name)
        if not data or len(data) > library.MAX_FILE:
            raise ValueError("Each file must be nonempty and at most 16 MiB.")
        source_id = uuid4().hex
        path = self.blobs / (source_id + suffix)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            count, size = db.execute("SELECT count(*),coalesce(sum(size),0) FROM sources WHERE space=?",
                                     (space_id,)).fetchone()
            if count >= library.MAX_FILES or size + len(data) > 192 * 1024**2:
                raise ValueError("This space has reached its attachment limit.")
            path.write_bytes(data)
            try:
                db.execute("INSERT INTO sources VALUES(?,?,?,?,?,?)", (source_id, space_id, name, kind, str(path), len(data)))
                db.commit()
            except sqlite3.Error:
                path.unlink(missing_ok=True)
                raise
        return self.source(source_id)

    def mount(self, space_id, folder):
        self.get(space_id)
        path = library.native_folder(folder)
        source_id = uuid4().hex
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            mounts = db.execute("SELECT * FROM sources WHERE kind='folder' AND space=?", (space_id,)).fetchall()
            if any(row["location"] == str(path) for row in mounts):
                raise ValueError("That folder is already attached.")
            if len(mounts) >= 8:
                raise ValueError("Attach up to eight local folders per space.")
            db.execute("INSERT INTO sources VALUES(?,?,?,?,?,?)", (source_id, space_id, path.name, "folder", str(path), 0))
        return self.source(source_id)

    def detach(self, space_id, source_id):
        with self.db() as db:
            row = db.execute("SELECT * FROM sources WHERE id=? AND space=?", (source_id, space_id)).fetchone()
            if row:
                db.execute("DELETE FROM sources WHERE id=?", (source_id,))
        if row and row["kind"] != "folder":
            Path(row["location"]).unlink(missing_ok=True)

    def notes(self, space_id):
        with self.db() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM notes WHERE space=? ORDER BY pinned DESC, rowid DESC LIMIT 100", (space_id,)
            )]

    def note(self, space_id, kind, value, state="active", pinned=False, tags="", importance=3):
        self.get(space_id)
        if kind not in ("fact", "skill", "preference", "summary"):
            raise ValueError("Choose fact, preference, skill, or summary.")
        value = text(value, "Memory entry", 1500)
        importance = max(1, min(5, int(importance or 3)))
        clean_tags = ", ".join(dict.fromkeys(
            part.strip().lower()[:24] for part in str(tags or "").split(",") if part.strip()
        ))[:160]
        note_id = uuid4().hex
        stamp = now()
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT id FROM notes WHERE space=? AND kind=? AND content=?", (space_id, kind, value)).fetchone()
            if existing:
                return existing[0]
            if db.execute("SELECT count(*) FROM notes WHERE space=?", (space_id,)).fetchone()[0] >= 100:
                raise ValueError("This space has 100 memory entries. Remove an entry before adding one.")
            db.execute(
                "INSERT INTO notes(id,space,kind,content,state,created,pinned,tags,importance,hits,last_used) VALUES(?,?,?,?,?,?,?,?,?,0,?)",
                (note_id, space_id, kind, value, state, stamp, int(bool(pinned)), clean_tags, importance, stamp),
            )
        return note_id

    def touch_notes(self, space_id, note_ids):
        if not note_ids:
            return
        stamp = now()
        with self.db() as db:
            db.executemany(
                "UPDATE notes SET hits=hits+1, last_used=? WHERE id=? AND space=?",
                [(stamp, nid, space_id) for nid in note_ids[:12]],
            )

    def delete_message(self, space_id, message_id):
        try:
            mid = int(message_id)
        except (TypeError, ValueError):
            raise ValueError("Choose a valid message id.")
        with self.db() as db:
            db.execute("DELETE FROM messages WHERE id=? AND space=?", (mid, space_id))

    def truncate_from(self, space_id, message_id):
        try:
            mid = int(message_id)
        except (TypeError, ValueError):
            raise ValueError("Choose a valid message id.")
        with self.db() as db:
            row = db.execute("SELECT * FROM messages WHERE id=? AND space=?", (mid, space_id)).fetchone()
            if not row:
                raise FileNotFoundError("Message not found.")
            db.execute("DELETE FROM messages WHERE space=? AND id>=?", (space_id, mid))
            return dict(row)

    def review_note(self, space_id, note_id, action, content=None, tags=None):
        with self.db() as db:
            if action == "remove":
                db.execute("DELETE FROM notes WHERE id=? AND space=?", (note_id, space_id))
            elif action == "keep":
                db.execute("UPDATE notes SET state='active' WHERE id=? AND space=?", (note_id, space_id))
            elif action == "pin":
                db.execute("UPDATE notes SET pinned=1 WHERE id=? AND space=?", (note_id, space_id))
            elif action == "unpin":
                db.execute("UPDATE notes SET pinned=0 WHERE id=? AND space=?", (note_id, space_id))
            elif action == "edit":
                value = text(content, "Memory entry", 1500)
                if tags is not None:
                    clean_tags = ", ".join(dict.fromkeys(
                        part.strip().lower()[:24] for part in str(tags).split(",") if part.strip()
                    ))[:160]
                    db.execute("UPDATE notes SET content=?, tags=? WHERE id=? AND space=?", (value, clean_tags, note_id, space_id))
                else:
                    db.execute("UPDATE notes SET content=? WHERE id=? AND space=?", (value, note_id, space_id))
            else:
                raise ValueError("Choose keep, pin, unpin, edit or remove.")

    def set_summary(self, space_id, summary, compacted_before):
        summary = text(summary, "Session summary", 3000, required=False)
        with self.db() as db:
            db.execute("UPDATE spaces SET summary=?, compacted_before=?, updated=? WHERE id=?",
                       (summary, int(compacted_before), now(), space_id))
        return self.get(space_id)

    def consolidate_notes(self, space_id):
        entries = self.notes(space_id)
        seen = {}
        to_remove = []
        for entry in entries:
            norm = " ".join(entry["content"].casefold().split())
            key = (entry["kind"], norm)
            if key in seen:
                to_remove.append(entry["id"])
            else:
                seen[key] = entry["id"]
        if to_remove:
            with self.db() as db:
                db.executemany("DELETE FROM notes WHERE id=? AND space=?", [(nid, space_id) for nid in to_remove])
        return {"removed": len(to_remove), "remaining": len(entries) - len(to_remove)}

    def routines(self, space_id):
        with self.db() as db:
            return [dict(row) for row in db.execute("SELECT * FROM routines WHERE space=? ORDER BY rowid DESC", (space_id,))]

    def routine(self, space_id, goal, minutes):
        if self.get(space_id)["kind"] != "agent":
            raise ValueError("Recurring work belongs to a personal agent.")
        goal = text(goal, "Routine instructions", 2500)
        if type(minutes) is not int or not 5 <= minutes <= 43200:
            raise ValueError("A routine interval must be between 5 and 43,200 minutes.")
        with self.db() as db:
            if db.execute("SELECT count(*) FROM routines WHERE space=?", (space_id,)).fetchone()[0] >= 20:
                raise ValueError("This agent has reached its 20-routine limit.")
            job_id = uuid4().hex
            next_run = (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat(timespec="seconds")
            db.execute("INSERT INTO routines(id,space,goal,minutes,enabled,next_run) VALUES(?,?,?,?,1,?)",
                       (job_id, space_id, goal, minutes, next_run))
        return job_id

    def set_routine(self, space_id, job_id, action):
        with self.db() as db:
            if action == "remove":
                db.execute("DELETE FROM routines WHERE id=? AND space=?", (job_id, space_id))
            elif action in {"pause", "resume"}:
                db.execute("UPDATE routines SET enabled=?,status=? WHERE id=? AND space=?",
                           (int(action == "resume"), "scheduled" if action == "resume" else "paused", job_id, space_id))
            else:
                raise ValueError("Choose pause, resume or remove.")

    def claim(self, space_id=None, job_id=None):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if job_id:
                row = db.execute("SELECT * FROM routines WHERE id=? AND space=?", (job_id, space_id)).fetchone()
            else:
                row = db.execute("SELECT * FROM routines WHERE enabled=1 AND next_run<=? ORDER BY next_run LIMIT 1",
                                 (now(),)).fetchone()
            if not row:
                return None
            next_time = (datetime.now(timezone.utc) + timedelta(minutes=row["minutes"])).isoformat(timespec="seconds")
            db.execute("UPDATE routines SET next_run=?,status='running' WHERE id=?", (next_time, row["id"]))
            return dict(row)

    def finish(self, job_id, status):
        with self.db() as db:
            db.execute("UPDATE routines SET status=? WHERE id=? AND status='running'", (status, job_id))

    def detail(self, space_id):
        return {**self.get(space_id), "messages": self.messages(space_id), "sources": self.sources(space_id),
                "notes": self.notes(space_id), "routines": self.routines(space_id)}

    def choose_branch(self, space_id, message_id, index):
        if type(message_id) is not int or type(index) is not int:
            raise ValueError("Choose a draft from the latest reply.")
        with self.db() as db:
            row = db.execute("SELECT * FROM messages WHERE space=? ORDER BY id DESC LIMIT 1", (space_id,)).fetchone()
            if not row or row["id"] != message_id or row["role"] != "assistant":
                raise ValueError("Only the latest reply can change branches.")
            details = json.loads(row["details"])
            drafts = details.get("branches", [])
            if not 0 <= index < len(drafts):
                raise ValueError("That draft is unavailable.")
            db.execute("UPDATE messages SET content=? WHERE id=?", (drafts[index], message_id))

    def repo_notes(self, repo_path):
        target = Path(repo_path).resolve()
        matched_spaces = set()
        with self.db() as db:
            for row in db.execute("SELECT space, location FROM sources WHERE kind='folder'").fetchall():
                try:
                    loc = Path(row["location"]).resolve()
                    if loc == target or loc.is_relative_to(target) or target.is_relative_to(loc):
                        matched_spaces.add(row["space"])
                except OSError:
                    continue
            if not matched_spaces:
                return []
            placeholders = ",".join("?" for _ in matched_spaces)
            rows = db.execute(
                f"SELECT kind, content FROM notes WHERE state='active' AND space IN ({placeholders}) ORDER BY rowid DESC LIMIT 8",
                tuple(matched_spaces),
            ).fetchall()
        return [f"{r['kind']}: {r['content'][:220]}" for r in rows]

    def promote_repo_note(self, repo_path, content, state="proposed"):
        target = Path(repo_path).resolve()
        matched = set()
        with self.db() as db:
            for row in db.execute("SELECT space, location FROM sources WHERE kind='folder'").fetchall():
                try:
                    if Path(row["location"]).resolve() == target:
                        matched.add(row["space"])
                except OSError:
                    continue
        for sid in matched:
            try:
                self.note(sid, "fact", content[:1500], state=state)
            except ValueError:
                pass
