import ast
from dataclasses import dataclass, asdict
from functools import lru_cache
from pathlib import Path
import json
import math
import re
import shutil
import sqlite3
import subprocess

from .config import DATA


LANGUAGES = {
    ".js": "javascript", ".jsx": "javascript", ".ts": "typescript", ".tsx": "tsx",
    ".rs": "rust", ".go": "go", ".java": "java", ".cs": "c_sharp", ".rb": "ruby",
    ".cpp": "cpp", ".c": "c", ".h": "c", ".swift": "swift",
}
SOURCE = {*LANGUAGES, ".py", ".md", ".txt", ".toml", ".yaml", ".yml", ".json",
          ".css", ".html", ".sql", ".sh", ".ps1", ".vue", ".svelte", ".xml"}
EXCLUDE = {".git", ".venv", ".localnet", "node_modules", "vendor", "dist", "build"}
STOP = set("the a an for and with that when from into this should would fix use to of in on is it".split())


@dataclass(frozen=True)
class Chunk:
    path: str
    name: str
    start: int
    end: int
    signature: str
    body: str
    links: tuple = ()

    @property
    def label(self):
        return f"{self.path}:{self.start}-{self.end} {self.name}"


@lru_cache(maxsize=32)
def parser_for(language):
    from tree_sitter_language_pack import get_parser
    return get_parser(language)


def parse(path, text, tree_mode):
    lines = text.splitlines()
    symbols = []
    links = set()
    suffix = Path(path).suffix.lower()
    if suffix == ".py":
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            tree = None
        if tree:
            for node in ast.walk(tree):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    links.update(alias.name for alias in node.names)
                    if isinstance(node, ast.ImportFrom) and node.module:
                        links.add(node.module.rsplit(".", 1)[-1])
                if isinstance(node, ast.Call):
                    if isinstance(node.func, ast.Name):
                        links.add(node.func.id)
                    elif isinstance(node.func, ast.Attribute):
                        links.add(node.func.attr)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    start = min([node.lineno, *(item.lineno for item in node.decorator_list)])
                    header = "\n".join(lines[start - 1:max(node.lineno, node.body[0].lineno - 1)])
                    doc = (ast.get_docstring(node) or "").splitlines()
                    symbols.append((node.name, start, node.end_lineno, (header + "\n" + " ".join(doc[:2])).strip()[:600]))
    elif tree_mode and suffix in LANGUAGES:
        try:
            raw = text.encode("utf-8")
            pending = [parser_for(LANGUAGES[suffix]).parse(raw).root_node]
            while pending:
                node = pending.pop()
                pending.extend(reversed(node.named_children))
                name = node.child_by_field_name("name")
                if name and any(word in node.type for word in ("function", "class", "method", "interface", "struct", "enum", "trait")):
                    start = node.start_point.row + 1
                    end = max(start, node.end_point.row + bool(node.end_point.column))
                    body = node.child_by_field_name("body")
                    last = body.start_byte if body else min(node.end_byte, node.start_byte + 400)
                    signature = raw[node.start_byte:last].decode("utf-8", "replace").strip()[:600]
                    symbols.append((name.text.decode("utf-8", "replace"), start, end, signature))
                if node.type in {"import_statement", "import_declaration", "use_declaration", "call_expression"}:
                    links.update(words(node.text[:220].decode("utf-8", "replace")))
        except (RuntimeError, LookupError, ImportError, OSError):
            pass
    for start in range(1, len(lines) + 1, 38):
        if not any(first == start and last >= min(start + 42, len(lines))
                   for _, first, last, _ in symbols):
            symbols.append((Path(path).stem, start, min(start + 42, len(lines)), lines[start - 1][:160]))
    return [Chunk(path, name, start, end, signature, "\n".join(lines[start - 1:end])[:16000],
                  tuple(sorted(links))[:80]) for name, start, end, signature in symbols]


def words(text):
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return [part for part in re.findall(r"[a-zA-Z][a-zA-Z0-9]*", text.lower())
            if len(part) > 1 and part not in STOP]


def tracked(root, limit, targets):
    output = subprocess.check_output(["git", "ls-files", "--stage", "-z"], cwd=root, timeout=30)
    selected = []
    for record in output.decode("utf-8", "replace").split("\0"):
        if not record:
            continue
        info, name = record.split("\t", 1)
        mode, blob, stage = info.split()
        path = Path(name)
        if mode not in {"100644", "100755"} or stage != "0" or EXCLUDE.intersection(path.parts):
            continue
        if path.suffix.lower() in SOURCE or name in targets:
            selected.append((name, blob))
    selected.sort(key=lambda row: row[0] not in targets)
    return selected[:limit]


def database():
    DATA.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DATA / "index.sqlite3", timeout=15)
    db.execute("CREATE TABLE IF NOT EXISTS chunks (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    return db


@lru_cache(maxsize=2)
def embedder(name):
    from fastembed import TextEmbedding
    return TextEmbedding(model_name=name, cache_dir=str(DATA / "embeddings"),
                         providers=["CPUExecutionProvider"])


def semantic(db, model, query, chunks, pool):
    import hashlib
    engine = embedder(model)
    cache = {}
    missing = {}
    keys = {}
    for index in pool:
        c = chunks[index]
        content = f"{c.path} {c.name}\n{c.signature}\n{c.body[:1600]}"
        key = model + ":" + hashlib.sha256(content.encode()).hexdigest()
        keys[index] = key
        row = db.execute("SELECT value FROM vectors WHERE key = ?", (key,)).fetchone()
        if row:
            cache[key] = json.loads(row[0])
        else:
            missing[key] = content
    if missing:
        for key, vector in zip(missing, engine.embed(list(missing.values()), batch_size=16), strict=True):
            cache[key] = vector.tolist()
            db.execute("INSERT OR REPLACE INTO vectors VALUES (?, ?)", (key, json.dumps(cache[key])))
    prompt = next(engine.query_embed(query)).tolist()
    def similarity(index):
        vector = cache[keys[index]]
        dot = sum(a * b for a, b in zip(prompt, vector))
        return dot / (math.sqrt(sum(x * x for x in vector)) or 1)
    return sorted(pool, key=similarity, reverse=True)


def fts_rank(db, chunks, terms):
    if not terms:
        return []
    try:
        db.execute("CREATE VIRTUAL TABLE temp.search USING fts5(path, name, body)")
    except sqlite3.OperationalError:
        return []
    db.executemany("INSERT INTO temp.search(rowid, path, name, body) VALUES (?, ?, ?, ?)",
                   ((i + 1, c.path, c.name, c.body) for i, c in enumerate(chunks)))
    query = " OR ".join(f'"{term}"' for term in sorted(terms)[:40])
    return [row[0] - 1 for row in db.execute(
        "SELECT rowid FROM temp.search WHERE search MATCH ? ORDER BY bm25(search, 3, 5, 1)", (query,))]


def exact_files(root, goal):
    rg = shutil.which("rg")
    symbols = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", goal)
    likely = [word for word in symbols if "_" in word or re.search(r"[a-z][A-Z]", word)]
    needles = list(dict.fromkeys([*likely, *words(goal)]))[:12]
    if not rg or not needles:
        return set()
    command = [rg, "--files-with-matches", "--null", "--fixed-strings", "--word-regexp",
               "--ignore-case", "--max-filesize", "200K", "--glob", "!.git"]
    for needle in needles:
        command.extend(("-e", needle))
    try:
        result = subprocess.run([*command, "--", "."], cwd=root, capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return set()
    return {name.replace("\\", "/").removeprefix("./")
            for name in result.stdout.decode("utf-8", "replace").split("\0") if name}


def pagerank_rank(chunks, seed_indices, iterations=8, damping=0.85):
    n = len(chunks)
    if n <= 1:
        return list(range(n))
    pool = list(range(min(n, 400)))
    def_by_word = {}
    for i in pool:
        for w in set(words(chunks[i].name + " " + Path(chunks[i].path).stem)):
            def_by_word.setdefault(w, []).append(i)
    edges = {}
    for i in pool:
        targets = set()
        for link in chunks[i].links:
            for w in words(link):
                for j in def_by_word.get(w, ()):
                    if j != i and chunks[j].path != chunks[i].path:
                        targets.add(j)
        if targets:
            edges[i] = list(targets)
    if not edges:
        return list(seed_indices)
    personalization = {i: 0.0 for i in pool}
    for rank, idx in enumerate(seed_indices[:32]):
        if idx in personalization:
            personalization[idx] = 1.0 / (1 + rank)
    total_p = sum(personalization.values()) or 1.0
    for i in personalization:
        personalization[i] /= total_p
    rank_vec = dict(personalization)
    for _ in range(iterations):
        nxt = {i: (1.0 - damping) * personalization[i] for i in pool}
        for i, outs in edges.items():
            share = damping * rank_vec[i] / len(outs)
            for j in outs:
                nxt[j] += share
        rank_vec = nxt
    return sorted(pool, key=rank_vec.get, reverse=True)


def retrieve(root, task, config, report):
    try:
        from importlib.util import find_spec
        tree_mode = find_spec("tree_sitter_language_pack") is not None
    except ImportError:
        tree_mode = False
    targets = set(task["targets"])
    terms = set(words(task["goal"]))
    chunks = []
    db = database()
    try:
        files = tracked(root, config["file_limit"], targets)
        reused = 0
        for path, blob in files:
            key = json.dumps([2, tree_mode, path, blob])
            row = db.execute("SELECT value FROM chunks WHERE key = ?", (key,)).fetchone()
            if row:
                chunks.extend(Chunk(**entry) for entry in json.loads(row[0]))
                reused += 1
                continue
            source = root / path
            if source.is_symlink() or not source.is_file() or source.stat().st_size > 200_000:
                continue
            try:
                source_text = source.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError):
                continue
            if "\x00" in source_text:
                continue
            parsed = parse(path, source_text, tree_mode)
            chunks.extend(parsed)
            db.execute("INSERT OR REPLACE INTO chunks VALUES (?, ?)",
                       (key, json.dumps([asdict(c) for c in parsed])))
        db.commit()
        report("index", f"{len(chunks)} chunks across {len(files)} tracked files · {reused} cached files")
        if not chunks:
            return []
        exact_paths = exact_files(root, task["goal"])
        def exact(i):
            c = chunks[i]
            return (24 * (c.path in targets) + 8 * len(terms.intersection(words(c.name)))
                    + 2 * (c.path in exact_paths)
                    + 4 * len(terms.intersection(words(c.path)))
                    + len(terms.intersection(words(c.body))))
        lexical = sorted(range(len(chunks)), key=exact, reverse=True)
        scores = {i: 0.045 if chunks[i].path in targets else 0.0 for i in lexical}
        rankings = [lexical, fts_rank(db, chunks, terms)]
        if config["embedding"]:
            try:
                pool = list(dict.fromkeys([*rankings[1][:120], *lexical[:120], *range(min(len(chunks), 128))]))[:320]
                rankings.append(semantic(db, config["embedding"], task["goal"], chunks, pool))
                db.commit()
                report("index", f"Reranked {len(pool)} chunks with CPU embeddings")
            except Exception as exc:
                report("index", f"Embeddings unavailable ({type(exc).__name__}). Using lexical retrieval.")
        for ranking in rankings:
            for rank, i in enumerate(ranking):
                scores[i] += 1 / (60 + rank)
        if config["graph"]:
            seed = sorted(scores, key=scores.get, reverse=True)
            pr = pagerank_rank(chunks, seed)
            for rank, i in enumerate(pr):
                scores[i] += 0.65 / (60 + rank)
        ranked = [chunks[i] for i in sorted(scores, key=scores.get, reverse=True)]
        chosen = [(c, False) for c in ranked[:config["chunks"]]]
        if config["graph"]:
            paths = {c.path for c, _ in chosen}
            links = {word for c, _ in chosen for text in c.links for word in words(text)}
            names = {word for c, _ in chosen for word in words(c.name)}
            for c in ranked:
                if c.path in paths or not c.signature:
                    continue
                if links.intersection(words(c.name + " " + Path(c.path).stem)) or names.intersection(
                        word for entry in c.links for word in words(entry)):
                    chosen.append((c, True))
                    paths.add(c.path)
                    if len(chosen) >= config["chunks"] + 5:
                        break
        return chosen
    finally:
        db.close()
