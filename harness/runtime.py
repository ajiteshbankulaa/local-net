from pathlib import Path
from urllib.request import Request, urlopen
import ctypes
import os
import re
import shutil
import subprocess
import threading

from .config import DATA, MODELS, ROOT, runtime_args, save_settings


HIDDEN = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def hardware():
    result = {"cpu_threads": os.cpu_count(), "ram_gib": None, "gpus": [],
              "git": bool(shutil.which("git")), "ripgrep": bool(shutil.which("rg"))}
    if os.name == "nt":
        class Memory(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                        *[(key, ctypes.c_ulonglong) for key in
                          ("total", "available", "total_page", "available_page",
                           "total_virtual", "available_virtual", "extended")]]
        memory = Memory()
        memory.length = ctypes.sizeof(memory)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
            result["ram_gib"] = round(memory.total / 2**30, 1)
            result["available_ram_gib"] = round(memory.available / 2**30, 1)
    elif hasattr(os, "sysconf"):
        result["ram_gib"] = round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30, 1)
    if shutil.which("nvidia-smi"):
        try:
            lines = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,memory.free", "--format=csv,noheader,nounits"],
                text=True, stderr=subprocess.DEVNULL, timeout=5, creationflags=HIDDEN)
            for line in lines.splitlines():
                name, total, used, free = line.rsplit(",", 3)
                result["gpus"].append(dict(
                    name=name.strip(), total_mib=int(total), used_mib=int(used), free_mib=int(free),
                ))
        except (ValueError, OSError, subprocess.SubprocessError):
            pass
    return result


def download_hf_gguf(repo, filename, progress=lambda *_: None):
    if not isinstance(repo, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo.strip()):
        raise ValueError("Enter a Hugging Face repo as owner/model-name.")
    if not isinstance(filename, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+\.gguf", filename.strip(), re.IGNORECASE):
        raise ValueError("Enter a valid .gguf filename (letters, digits, ., _, -).")
    repo = repo.strip()
    filename = filename.strip()
    folder = ROOT / "models"
    folder.mkdir(exist_ok=True)
    target = folder / filename
    from uuid import uuid4
    temporary = folder / (filename + f".{uuid4().hex}.part")
    if target.is_file():
        with target.open("rb") as existing:
            if existing.read(4) == b"GGUF":
                return target
        raise ValueError(f"Existing file is not a GGUF: {target}")
    try:
        req = Request(f"https://huggingface.co/{repo}/resolve/main/{filename}", headers={"User-Agent": "LocalNet/2.0"})
        with urlopen(req, timeout=45) as response:
            total = int(response.headers.get("Content-Length", 0))
            if total and shutil.disk_usage(folder).free < total + 256 * 1024**2:
                raise ValueError("There is not enough free disk space for this model.")
            first = response.read(4)
            if first != b"GGUF":
                raise ValueError("The download did not start with a GGUF header.")
            received = 4
            with temporary.open("wb") as stream:
                stream.write(first)
                while block := response.read(1024 * 1024):
                    stream.write(block)
                    received += len(block)
                    progress(received, total)
            if total and received != total:
                raise ValueError("The model download ended early.")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def download_model(model, progress=lambda *_: None):
    if model not in MODELS:
        raise ValueError("Choose a model from the catalog.")
    _, repo, filename = MODELS[model]
    return download_hf_gguf(repo, filename, progress)


def autotune_hardware(config):
    info = hardware()
    tuned = dict(config)
    gguf_path = Path(config["gguf"]) if config.get("gguf") else None
    if gguf_path and not gguf_path.is_absolute():
        gguf_path = ROOT / gguf_path
    gguf_mib = (gguf_path.stat().st_size / (1024 ** 2)) if (gguf_path and gguf_path.is_file()) else 1840
    notes = []

    gpus = info.get("gpus") or []
    if gpus:
        gpu = gpus[0]
        total_vram = gpu["total_mib"]
        free_vram = gpu.get("free_mib", max(0, total_vram - gpu["used_mib"]))
        kv_est = int((tuned.get("context", 4096) / 4096) * 200)
        usable = free_vram - 220 - kv_est
        mb_per_layer = max(24.0, gguf_mib / 36.0)
        if usable >= gguf_mib * 1.02:
            tuned["layers"] = 99
            tuned["flash"] = "on"
            tuned["cache"] = "q8_0"
            tuned["batch"] = 512
            tuned["ubatch"] = 256
            notes.append(f"Full GPU offload (99 layers · {free_vram} MiB free VRAM on {gpu['name']})")
        elif usable >= 200:
            est_layers = max(1, min(32, int((usable * 0.85) // mb_per_layer)))
            tuned["layers"] = est_layers
            tuned["flash"] = "on"
            tuned["cache"] = "q8_0"
            tuned["batch"] = 256
            tuned["ubatch"] = 128
            notes.append(f"VRAM-safe partial offload ({est_layers} layers fit in {free_vram} MiB free VRAM)")
        else:
            # Never spill layers into Windows WDDM Shared System Memory over PCIe
            tuned["layers"] = 0
            tuned["flash"] = "off"
            tuned["cache"] = "f16"
            tuned["batch"] = 512
            tuned["ubatch"] = 256
            notes.append(f"Only {free_vram} MiB free VRAM ({gpu['used_mib']} MiB used by other apps) → CPU-only (0 layers) to avoid PCIe thrashing")
    else:
        tuned["layers"] = 0
        tuned["flash"] = "off"
        tuned["cache"] = "f16"
        tuned["batch"] = 512
        tuned["ubatch"] = 256
        notes.append("CPU mode tuned (512/256 batching)")

    if tuned.get("spec_decoding", "none") in ("", "none"):
        tuned["spec_decoding"] = "ngram-cache"
    cpus = info.get("cpu_threads") or 8
    tuned["threads"] = max(4, min(12, cpus // 2))
    notes.append(f"{tuned['threads']} physical CPU threads · {tuned['spec_decoding']} spec")
    saved = save_settings(tuned)
    return {"settings": saved, "summary": " · ".join(notes)}


class Runtime:
    def __init__(self):
        self.process = None
        self.lock = threading.RLock()
        self.download = {}

    def snapshot(self):
        with self.lock:
            code = self.process.poll() if self.process else None
            return {"managed": self.process is not None and code is None, "exit_code": code,
                    "download": dict(self.download), "files": [str(p) for p in sorted((ROOT / "models").glob("*.gguf"))]}

    def start(self, config):
        with self.lock:
            if self.snapshot()["managed"]:
                raise ValueError("The managed runtime is already running.")
            if not config["gguf"] or not (ROOT / config["gguf"]).is_file():
                raise ValueError("Select a downloaded model or enter a valid GGUF path.")
            if not config["gguf"].lower().endswith(".gguf"):
                raise ValueError("Select a .gguf model file.")
            if config["mmproj"] and (not config["mmproj"].lower().endswith(".gguf")
                                     or not (ROOT / config["mmproj"]).is_file()):
                raise ValueError("Enter a valid vision projector GGUF path.")
            if not config["endpoint"].startswith("http://"):
                raise ValueError("For the managed runtime, use a local HTTP endpoint.")
            DATA.mkdir(exist_ok=True)
            with (DATA / "runtime.log").open("wb") as out:
                self.process = subprocess.Popen(runtime_args(config), cwd=ROOT, stdout=out, stderr=out,
                                                stdin=subprocess.DEVNULL, creationflags=HIDDEN)
            return self.snapshot()

    def stop(self):
        with self.lock:
            if self.snapshot()["managed"]:
                self.process.terminate()
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
            return self.snapshot()

    def begin_download(self, model):
        with self.lock:
            if model not in MODELS or self.download.get("status") == "downloading":
                raise ValueError("Choose an available model. Only one download can run at a time.")
            self.download = {"status": "downloading", "model": model, "received": 0, "total": 0}
        def perform():
            def progress(received, total):
                with self.lock:
                    self.download.update(received=received, total=total)
            try:
                path = download_model(model, progress)
                with self.lock:
                    self.download.update(status="ready", path=str(path))
            except (ValueError, OSError) as exc:
                with self.lock:
                    self.download.update(status="failed", error=str(exc))
        threading.Thread(target=perform, daemon=True).start()
        return self.snapshot()

    def begin_custom_download(self, repo, filename):
        with self.lock:
            if self.download.get("status") == "downloading":
                raise ValueError("Wait for the current model download to finish.")
            if not isinstance(repo, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo.strip()):
                raise ValueError("Enter a Hugging Face repo as owner/model-name.")
            if not isinstance(filename, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+\.gguf", filename.strip(), re.IGNORECASE):
                raise ValueError("Enter a valid .gguf filename.")
            self.download = {"status": "downloading", "model": filename.strip(), "received": 0, "total": 0}
        def perform():
            def progress(received, total):
                with self.lock:
                    self.download.update(received=received, total=total)
            try:
                path = download_hf_gguf(repo, filename, progress)
                with self.lock:
                    self.download.update(status="ready", path=str(path))
            except (ValueError, OSError) as exc:
                with self.lock:
                    self.download.update(status="failed", error=str(exc))
        threading.Thread(target=perform, daemon=True).start()
        return self.snapshot()
