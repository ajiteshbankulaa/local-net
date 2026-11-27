"""Private, scale-to-zero llama.cpp inference for Local Net."""

import hashlib
import os
from pathlib import Path
import subprocess
import time
from urllib.request import urlopen

import modal


APP_NAME = "local-net-inference"
MODEL = "qwen2.5-coder-7b"
WEIGHTS = Path("/weights")
FILENAME = "Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf"
WEIGHT_SHA256 = "1664fccab734674a50763490a8c6931b70e3f2f8ec10031b54806d30e5f956b6"
WEIGHT_URL = (
    "https://huggingface.co/bartowski/Qwen2.5-Coder-7B-Instruct-GGUF"
    "/resolve/c7e22700a8b82addfa3591d8410baad1a2bde144/" + FILENAME
)
PORT = 8080
PLANNER = os.environ.get("LOCALNET_MODAL_VARIANT") == "planner"
if PLANNER:
    APP_NAME = "local-net-planner"
    MODEL = "qwen2.5-coder-14b"
    FILENAME = "Qwen2.5-Coder-14B-Instruct-Q4_K_M.gguf"
    WEIGHT_SHA256 = "2946d28c9e1bb2bcae6d42e8678863a31775df6f740315c7d7e6d6b6411f5937"
    WEIGHT_URL = "https://huggingface.co/bartowski/Qwen2.5-Coder-14B-Instruct-GGUF/resolve/main/" + FILENAME
GPU = os.environ.get("LOCALNET_MODAL_GPU", "T4")
if GPU not in {"T4", "L4"}:
    raise ValueError("LOCALNET_MODAL_GPU must be T4 or L4.")

app = modal.App(APP_NAME)
weights = modal.Volume.from_name("local-net-weights", create_if_missing=True)
variant_env = {"LOCALNET_MODAL_VARIANT": "planner"} if PLANNER else {}
server_image = modal.Image.from_registry(
    "ghcr.io/ggml-org/llama.cpp:server-cuda", add_python="3.12"
).entrypoint([]).env(variant_env)


@app.function(
    image=modal.Image.debian_slim(python_version="3.12").env(variant_env),
    volumes={str(WEIGHTS): weights},
    timeout=1200,
    max_containers=1,
    scaledown_window=2,
)
def cache_model():
    target = WEIGHTS / FILENAME
    if target.is_file():
        return target.name
    pending = target.with_suffix(".part")
    try:
        with urlopen(WEIGHT_URL, timeout=120) as response, pending.open("wb") as output:
            digest = hashlib.sha256()
            while chunk := response.read(1024 * 1024):
                output.write(chunk)
                digest.update(chunk)
        if digest.hexdigest() != WEIGHT_SHA256:
            raise ValueError("Downloaded weights did not match the pinned SHA-256.")
        pending.replace(target)
        weights.commit()
    finally:
        pending.unlink(missing_ok=True)
    return target.name


@app.local_entrypoint()
def prepare():
    print(f"Cached {cache_model.remote()}")


@app.function(
    image=server_image, gpu=GPU, cpu=1, memory=4096 if PLANNER else 6144,
    volumes={str(WEIGHTS): weights}, min_containers=0, max_containers=1,
    scaledown_window=2 if PLANNER else 30, timeout=180 if PLANNER else 300,
)
@modal.web_server(PORT, startup_timeout=120, requires_proxy_auth=True)
def serve():
    model_path = WEIGHTS / FILENAME
    if not model_path.is_file():
        raise FileNotFoundError("Run the Modal cache_model function before deploying the worker.")
    server = subprocess.Popen([
        "/app/llama-server", "--model", str(model_path), "--alias", MODEL,
        "--host", "0.0.0.0", "--port", str(PORT),
        "--ctx-size", "8192", "--parallel", "1", "--n-gpu-layers", "99",
        "--jinja", "--no-ui",
    ])
    deadline = time.monotonic() + 100
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(f"llama-server exited during startup ({server.returncode}).")
        try:
            with urlopen(f"http://127.0.0.1:{PORT}/health", timeout=1):
                return
        except OSError:
            time.sleep(0.5)
    server.terminate()
    raise TimeoutError("llama-server did not finish loading the model.")
