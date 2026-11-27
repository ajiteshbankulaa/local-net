"""Local attachments and bounded, read-only folder access."""

from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from pathlib import Path, PurePosixPath
import io
import os
import re
import shutil
import stat
import subprocess

from .engine import safe_path
from .runtime import HIDDEN
from .config import ROOT


TEXT = set(".txt .md .csv .tsv .json .yaml .yml .toml .xml .log .py .js .ts .tsx .jsx .css .html .sql .rs .go .ps1 .java .cs .cpp".split())
IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
IGNORED = {".git", ".localnet", ".venv", ".ssh", ".aws", "node_modules", "__pycache__", "dist", "build"}
MAX_FILE = 16 * 1024**2
MAX_TEXT = 160_000
MAX_FILES = 250


def relative_path(name):
    if not isinstance(name, str) or len(name) > 300:
        raise ValueError("A file path must be at most 300 characters.")
    return safe_path(name)


def attachment_bytes(encoded):
    if not isinstance(encoded, str) or len(encoded) > (MAX_FILE + 2) // 3 * 4:
        raise ValueError("Each attachment can be up to 16 MiB.")
    try:
        return b64decode(encoded, validate=True)
    except Base64Error as exc:
        raise ValueError("Invalid attachment data.") from exc


def suffix_of(name):
    path = relative_path(name)
    suffix = path.suffix.lower()
    if suffix not in TEXT | IMAGES.keys() | {".pdf"}:
        raise ValueError(f"Unsupported attachment type: {suffix or 'no extension'}.")
    return suffix


def is_link(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def native_folder(text):
    if not isinstance(text, str) or not text or len(text) > 1000:
        raise ValueError("Enter a local folder path.")
    root = Path(text).expanduser()
    if not root.is_absolute() or root.anchor.startswith("\\\\") or not root.is_dir():
        raise ValueError("Enter an absolute folder on a local drive.")
    result = root.resolve(strict=True)
    if result.anchor.startswith("\\\\") or result == Path(result.anchor) or result == Path.home().resolve():
        raise ValueError("Choose a specific project folder.")
    return result


def folder_files(root):
    try:
        root = native_folder(root)
    except (ValueError, OSError):
        return
    visited = 0
    result_count = 0
    for directory, dirs, names in os.walk(root):
        current = Path(directory)
        visited += 1
        if visited > 300:
            return
        try:
            if not current.resolve().is_relative_to(root):
                dirs.clear()
                continue
            dirs[:] = sorted(name for name in dirs if name.lower() not in IGNORED
                             and not name.startswith(".") and not is_link(current / name))
        except OSError:
            dirs.clear()
            continue
        for name in sorted(names):
            if name.startswith(".") or Path(name).suffix.lower() not in TEXT | IMAGES.keys() | {".pdf"}:
                continue
            path = current / name
            try:
                if not is_link(path) and path.stat().st_size <= MAX_FILE and path.resolve().is_relative_to(root):
                    yield path.relative_to(root).as_posix()
                    result_count += 1
                    if result_count >= MAX_FILES:
                        return
            except OSError:
                continue


def mounted_file(root, name):
    base = native_folder(root)
    relative = relative_path(name)
    if any(part.startswith(".") or part.lower() in IGNORED for part in relative.parts):
        raise ValueError("That file is outside the visible mount.")
    target = base.joinpath(*relative.parts)
    if (not target.resolve(strict=True).is_relative_to(base) or not target.is_file()
            or any(is_link(path) for path in [target, *target.parents] if path != base and path.is_relative_to(base))
            or target.stat().st_size > MAX_FILE):
        raise ValueError("That file is unavailable from this mount.")
    return target


def extract(path, name):
    suffix = PurePosixPath(name).suffix.lower()
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
            from pypdf.errors import PyPdfError
        except ImportError:
            return [("", "PDF support requires pypdf. Use Runtime → Install attachment tools.")]
        try:
            reader = PdfReader(io.BytesIO(path.read_bytes()))
            if reader.is_encrypted and not reader.decrypt(""):
                return [("", "This PDF is encrypted.")]
            pages = []
            remaining = MAX_TEXT
            for index, page in enumerate(reader.pages, 1):
                if index > 80 or remaining <= 0:
                    break
                content = " ".join((page.extract_text() or "").split())[:remaining]
                if content:
                    pages.append((f"p. {index}", content))
                    remaining -= len(content)
            return pages or [("", "No searchable text was found. Scanned pages need OCR before import.")]
        except (PyPdfError, ValueError, OSError, RuntimeError) as exc:
            return [("", f"PDF text could not be extracted ({type(exc).__name__}).")]
    if suffix in IMAGES:
        commands = []
        if shutil.which("tesseract") and suffix != ".webp":
            commands.append(["tesseract", str(path), "stdout"])
        if os.name == "nt" and shutil.which("powershell.exe"):
            commands.append(["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
                             str(ROOT / "SetupTools" / "Image_OCR.ps1"), str(path.resolve())])
        for command in commands:
            try:
                result = subprocess.run(command, capture_output=True, timeout=9, creationflags=HIDDEN)
                content = result.stdout.decode("utf-8", "replace").strip()
                if result.returncode == 0 and content:
                    return [("OCR", content[:MAX_TEXT])]
            except (OSError, subprocess.SubprocessError):
                pass
        return [("", "Image available. Use a vision-capable local endpoint for visual analysis.")]
    return [("", path.read_bytes()[:MAX_TEXT].decode("utf-8-sig", "replace"))]


def image_content(path, name):
    mime = IMAGES.get(PurePosixPath(name).suffix.lower())
    raw = path.read_bytes()
    signatures = {"image/png": raw.startswith(b"\x89PNG\r\n\x1a\n"),
                  "image/jpeg": raw.startswith(b"\xff\xd8\xff"),
                  "image/webp": raw.startswith(b"RIFF") and raw[8:12] == b"WEBP"}
    if not mime or not signatures[mime]:
        raise ValueError("Uploaded image format does not match its filename.")
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64encode(raw).decode('ascii')}"}}


def terms(text):
    return set(re.findall(r"\w{2,}", text.casefold()))


def excerpts(query, label, parts):
    words = terms(query) - {"what", "about", "this", "that", "with", "from", "please", "the", "and", "for", "you"}
    result = []
    for section, text in parts:
        for start in range(0, len(text), 620):
            snippet = text[start:start + 760].strip()
            if not snippet:
                continue
            title = f"{label} {section}".strip()
            score = 3 * len(words & terms(label)) + len(words & terms(snippet))
            result.append((score, title, snippet))
    return result
