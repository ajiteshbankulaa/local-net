from pathlib import PurePosixPath
from urllib.request import Request, urlopen
from uuid import uuid4
from zipfile import ZipFile
import hashlib
import importlib
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import time

from .config import DATA, MODELS, ROOT, load_settings, save_settings
from .engine import model_ids
from .files import atomic_text
from .runtime import HIDDEN, download_model, hardware


VERSION = "b12445"
BACKENDS = {
    "cuda": (
        ("llama-b12445-bin-win-cuda-12.4-x64.zip", "f9fed2ff62227c70130a227e035fdd58a727aba44b5e4811e527d08ab04149c0"),
        ("cudart-llama-bin-win-cuda-12.4-x64.zip", "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6"),
    ),
    "vulkan": (("llama-b12445-bin-win-vulkan-x64.zip", "d6c15162dbeb03470a65ab095f9a8ee1b8dfe5125352f9bc64296a5ac5dabe11"),),
    "cpu": (("llama-b12445-bin-win-cpu-x64.zip", "2a224215f248cd32eab5f79a0478ed36492dfeb0c05ac85a82884d6afb386ffc"),),
    "cpu-arm64": (("llama-b12445-bin-win-cpu-arm64.zip", "06760f53baa61ab74f466b02eb4250653cbf8defc0e3ad6d8ac36df4992337e8"),),
    "vulkan-arm64": (("llama-b12445-bin-win-vulkan-arm64.zip", "f0c79a482bded761bd9dc67ef51214e62d64ff85523b83ff7bb25eeec6a97261"),),
}
PACKAGES = DATA / f"packages-{sys.version_info.major}.{sys.version_info.minor}"
ATTACHMENTS = DATA / f"attachments-{sys.version_info.major}.{sys.version_info.minor}"


def packages_on_path():
    for package_path in (PACKAGES, ATTACHMENTS):
        if package_path.joinpath(".ready").exists() and str(package_path) not in sys.path:
            sys.path.append(str(package_path))
            importlib.invalidate_caches()


def pdf_available():
    return importlib.util.find_spec("pypdf") is not None


def install_attachments():
    if pdf_available():
        return
    DATA.mkdir(parents=True, exist_ok=True)
    with (DATA / "attachments-install.log").open("wb") as output:
        result = subprocess.run(
            [sys.executable, "-m", "pip", "--isolated", "install", "--disable-pip-version-check",
             "--index-url", "https://pypi.org/simple", "--target", str(ATTACHMENTS), "--upgrade", "pypdf"],
            stdout=output, stderr=output, timeout=180, creationflags=HIDDEN,
        )
    if result.returncode:
        raise ValueError("PDF tools could not be installed. See attachments-install.log in the data directory.")
    atomic_text(ATTACHMENTS / ".ready", "Installed\n")
    packages_on_path()


def install_packages(report):
    if PACKAGES.joinpath(".ready").exists():
        packages_on_path()
        return
    DATA.mkdir(parents=True, exist_ok=True)
    with (DATA / "rag-install.log").open("wb") as output:
        result = subprocess.run(
            [sys.executable, "-m", "pip", "--isolated", "install", "--disable-pip-version-check",
             "--index-url", "https://pypi.org/simple", "--target", str(PACKAGES), "--upgrade",
             "-r", str(ROOT / "requirements-rag.txt")],
            stdout=output, stderr=output, timeout=900, creationflags=HIDDEN,
        )
    if result.returncode:
        raise ValueError("Optional RAG installation failed. See rag-install.log in the Local Net data directory.")
    atomic_text(PACKAGES / ".ready", "Installed\n")
    packages_on_path()


def download_archive(filename, digest, temp, report):
    url = f"https://github.com/ggml-org/llama.cpp/releases/download/{VERSION}/{filename}"
    request = Request(url, headers={"User-Agent": "LocalNet/1.0"})
    checksum = hashlib.sha256()
    with urlopen(request, timeout=60) as response, temp.open("wb") as stream:
        total = int(response.headers.get("Content-Length", 0))
        if total and shutil.disk_usage(temp.parent).free < total + 256 * 1024**2:
            raise ValueError("There is not enough free disk space for the runtime.")
        downloaded = 0
        while block := response.read(1024 * 1024):
            downloaded += len(block)
            if downloaded > 1_800_000_000:
                raise ValueError("The runtime archive is larger than expected.")
            checksum.update(block)
            stream.write(block)
            report("runtime", f"Downloading {filename}", downloaded, total)
    if checksum.hexdigest() != digest:
        raise ValueError(f"Runtime archive integrity check failed for {filename}.")


def unpack_archive(temp, folder):
    with ZipFile(temp) as archive:
        members = [member for member in archive.infolist() if not member.is_dir()]
        if sum(member.file_size for member in members) + 32 * 1024**2 > shutil.disk_usage(folder).free:
            raise ValueError("There is not enough disk space to extract the runtime.")
        for member in members:
            name = PurePosixPath(member.filename.replace("\\", "/")).name
            if not re.fullmatch(r"[A-Za-z0-9_.+-]+", name) or not name.lower().endswith((".dll", ".exe")):
                continue
            path = folder / name
            with archive.open(member) as source, path.open("wb") as target:
                shutil.copyfileobj(source, target)


def install_runtime(backend, report):
    folder = DATA / "runtime" / VERSION / backend
    executable = folder / "llama-server.exe"
    if executable.is_file() and (folder / ".ready").exists():
        return executable
    folder.mkdir(parents=True, exist_ok=True)
    for filename, digest in BACKENDS[backend]:
        temp = folder / (uuid4().hex + ".part")
        try:
            download_archive(filename, digest, temp, report)
            report("runtime", f"Extracting {filename}")
            unpack_archive(temp, folder)
        finally:
            temp.unlink(missing_ok=True)
    if not executable.is_file():
        raise ValueError("The runtime did not include llama-server.exe.")
    atomic_text(folder / ".ready", VERSION + "\n")
    return executable


def port_for_setup():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", 8080))
        except OSError:
            sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def install(values, runtime, report):
    backend, model = values.get("backend"), values.get("model")
    if backend not in {"cpu", "cuda", "vulkan"} or model not in MODELS:
        raise ValueError("Select a hardware profile and catalog model.")
    if os.name != "nt":
        raise ValueError("Guided runtime installation is available on Windows. Connect a local server in Runtime.")
    if platform.machine().lower() in {"arm64", "aarch64"}:
        if backend == "cuda":
            raise ValueError("Choose CPU or Vulkan for Windows on Arm.")
        backend += "-arm64"
    if runtime.snapshot()["managed"]:
        raise ValueError("Stop the managed runtime before reinstalling or switching models.")
    report("runtime", "Preparing llama.cpp")
    binary = install_runtime(backend, report)
    report("model", f"Preparing {MODELS[model][0]}")
    gguf = download_model(model, lambda done, total: report("model", f"Downloading {MODELS[model][0]}", done, total))
    config = load_settings()
    config.update(llama=str(binary), gguf=str(gguf), mmproj="", model="",
                  endpoint=f"http://127.0.0.1:{port_for_setup()}/v1",
                  auto_start=values.get("auto_start") is True)
    config["layers"] = 0 if backend.startswith("cpu") else 12
    if backend == "cuda":
        gpus = hardware()["gpus"]
        if gpus:
            gpu = gpus[0]
            config["layers"] = max(0, min(32, (gpu["total_mib"] - gpu["used_mib"] - 650) // 75))
    # CPU fallback may need f16 even when a previous custom profile used quantized KV.
    if backend.startswith("cpu"):
        config.update(cache="f16", flash="auto")
    if values.get("rag") is True:
        report("rag", "Installing optional CPU embeddings and AST parsers")
        try:
            install_packages(report)
            config["embedding"] = config["embedding"] or "BAAI/bge-small-en-v1.5"
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            report("warning", f"Optional RAG could not be installed. {exc}")
    report("start", "Starting the local model")
    save_settings(config)
    runtime.start(config)
    deadline = time.monotonic() + 110
    while time.monotonic() < deadline and runtime.snapshot()["managed"]:
        try:
            if model_ids(config):
                config["onboarded"] = True
                save_settings(config)
                return
        except (ValueError, OSError):
            pass
        time.sleep(1.5)
    raise ValueError("The model did not become ready. Open Runtime to read the server log and adjust hardware settings.")
