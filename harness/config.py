from copy import deepcopy
from pathlib import Path
from urllib.parse import urlsplit
import ipaddress
import json
import os
import re

from .files import atomic_json, read_json


ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("LOCALNET_DATA_DIR", ROOT / ".localnet")).expanduser().resolve()
MODAL_PROXY_FILE = DATA / "modal.proxy"
CLOUDS = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
}
DEFAULTS = {
    "endpoint": "http://127.0.0.1:8080/v1", "model": "", "subagent_model": "", "subagent_model_profile": "", "llama": "llama-server",
    "gguf": "", "mmproj": "", "context": 4096, "budget": 2400, "layers": 24, "cache": "f16",
    "flash": "auto", "profile": "balanced", "chunks": 10, "graph": True,
    "embedding": "", "grammar": False, "disable_thinking": True, "tokenizer": False,
    "temperature": 0.18, "diversity": 0.65, "top_p": 0.92, "output": 1152,
    "retries": 2, "candidates": 3, "refine": True, "model_timeout": 180,
    "check_timeout": 120, "file_limit": 2000, "cloud": "", "cloud_model": "",
    "theme": "dark", "thinking": "medium", "memory": "both", "remember": False,
    "librarian": True, "diagnose": True, "critic": False, "auto_apply": True,
    "library_instructions": "", "diagnosis_instructions": "", "coder_instructions": "",
    "critic_instructions": "",
    "threads": 0, "batch": 128, "ubatch": 128, "advisors": "",
    "auto_start": False, "onboarded": False,
    "worktree_links": True, "coder_tool_steps": 2,
    "parallel_slots": 2, "spec_decoding": "ngram-cache", "spec_draft_gguf": "",
    "thinking_mode": "auto", "thinking_budget": -1, "thinking_steer": "",
    "model_profiles": [], "pipeline": [],
    "modal_endpoint": "", "modal_model": "qwen2.5-coder-7b", "modal_context": 8192,
    "modal_planner_endpoint": "",
}
PRESETS = {
    "fast": dict(context=4096, budget=2000, layers=24, cache="f16", chunks=7,
                 retries=1, candidates=2, output=1024, refine=False, diagnose=False, critic=False, coder_tool_steps=1),
    "balanced": dict(context=4096, budget=2400, layers=24, cache="f16", chunks=10,
                     retries=2, candidates=3, output=1152, refine=True, diagnose=True, critic=False, coder_tool_steps=2),
    "deep": dict(context=6144, budget=3200, layers=24, cache="q8_0", chunks=16,
                 retries=3, candidates=5, output=1600, refine=True, diagnose=True, critic=True, coder_tool_steps=4),
}
THINKING = {
    "instant": (1, 0, 512, False, False, False),
    "very low": (1, 0, 768, True, False, False),
    "low": (1, 2, 1024, True, False, False),
    "medium": (2, 3, 1152, True, True, False),
    "high": (2, 4, 1280, True, True, False),
    "ultra": (3, 4, 1408, True, True, True),
    "ultra high": (3, 5, 1536, True, True, True),
    "max": (4, 6, 1664, True, True, True),
    "max+": (4, 7, 1792, True, True, True),
    "max++": (5, 8, 2048, True, True, True),
}
MODELS = {
    "qwen25-1.5b": ("Qwen2.5 Coder 1.5B · Q4_K_M (0.9 GB · Ultra-fast)", "bartowski/Qwen2.5-Coder-1.5B-Instruct-GGUF",
                    "Qwen2.5-Coder-1.5B-Instruct-Q4_K_M.gguf"),
    "llama32-1b": ("Llama 3.2 1B · Q6_K (1.0 GB · Blazing fast)", "bartowski/Llama-3.2-1B-Instruct-GGUF",
                   "Llama-3.2-1B-Instruct-Q6_K.gguf"),
    "qwen25-iq4": ("Qwen2.5 Coder 3B · IQ4_XS (1.6 GB · Faster 3B)", "bartowski/Qwen2.5-Coder-3B-Instruct-GGUF",
                   "Qwen2.5-Coder-3B-Instruct-IQ4_XS.gguf"),
    "qwen25": ("Qwen2.5 Coder 3B · Q4_K_M (1.8 GB · Balanced 4GB GPU)", "bartowski/Qwen2.5-Coder-3B-Instruct-GGUF",
               "Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf"),
    "llama32": ("Llama 3.2 3B · Q4_K_M (1.9 GB · Generalist 4GB GPU)", "bartowski/Llama-3.2-3B-Instruct-GGUF",
                "Llama-3.2-3B-Instruct-Q4_K_M.gguf"),
    "gemma3-4b": ("Gemma 3 4B IT · Q4_K_M (2.3 GB · Strong generalist)", "bartowski/google_gemma-3-4b-it-GGUF",
                  "google_gemma-3-4b-it-Q4_K_M.gguf"),
    "phi4-mini": ("Phi-4 Mini 3.8B · Q4_K_M (2.3 GB · Strong reasoning)", "bartowski/microsoft_Phi-4-mini-instruct-GGUF",
                  "microsoft_Phi-4-mini-instruct-Q4_K_M.gguf"),
    "qwen35": ("Qwen3.5 4B · Q4_K_M (2.8 GB · Rich 4B)", "ggml-org/Qwen3.5-4B-GGUF",
               "Qwen3.5-4B-Q4_K_M.gguf"),
    "qwen25-7b-iq4": ("Qwen2.5 Coder 7B · IQ4_XS (3.9 GB · High quality)", "bartowski/Qwen2.5-Coder-7B-Instruct-GGUF",
                      "Qwen2.5-Coder-7B-Instruct-IQ4_XS.gguf"),
    "deepseek-r1-7b": ("DeepSeek R1 Distill 7B · Q4_K_M (4.4 GB · Deep reasoning)", "bartowski/DeepSeek-R1-Distill-Qwen-7B-GGUF",
                       "DeepSeek-R1-Distill-Qwen-7B-Q4_K_M.gguf"),
}
RANGES = {
    "context": (2048, 65536), "budget": (800, 55000), "layers": (0, 999),
    "chunks": (2, 32), "output": (256, 8192), "retries": (1, 5),
    "candidates": (0, 8), "model_timeout": (10, 1200), "check_timeout": (5, 1800),
    "file_limit": (10, 20000), "temperature": (0, 1.5), "diversity": (0, 1.5),
    "top_p": (0.05, 1),
    "threads": (0, 256), "batch": (16, 4096), "ubatch": (16, 4096),
    "coder_tool_steps": (0, 6), "parallel_slots": (1, 4), "thinking_budget": (-1, 4096),
    "modal_context": (2048, 32768),
}
CHOICES = {
    "cache": {"f16", "q8_0", "q4_0"}, "flash": {"auto", "on", "off"},
    "profile": {*PRESETS, "custom"}, "cloud": {"", *CLOUDS},
    "theme": {"light", "dark", "system", "editorial", "daylight", "obsidian", "cyber"},
    "embedding": {"", "BAAI/bge-small-en-v1.5", "nomic-ai/nomic-embed-text-v1.5"},
    "thinking": {*THINKING, "custom"}, "memory": {"json", "markdown", "both"},
    "spec_decoding": {"none", "ngram-cache", "ngram-simple", "draft"},
    "thinking_mode": {"auto", "on", "off"},
}
DEFAULT_PIPELINE = [
    {"id": "librarian", "kind": "librarian", "name": "Librarian", "enabled": True,
     "model_profile": "", "max_tokens": 384, "temperature": 0.12, "tool_steps": 0, "instructions": ""},
    {"id": "diagnose", "kind": "diagnose", "name": "Architect & Diagnose", "enabled": True,
     "model_profile": "", "max_tokens": 512, "temperature": 0.12, "tool_steps": 0, "instructions": ""},
    {"id": "coder", "kind": "coder", "name": "Worktree ReAct Coder", "enabled": True,
     "model_profile": "", "max_tokens": 1152, "temperature": 0.18, "tool_steps": 2, "instructions": ""},
    {"id": "critic", "kind": "critic", "name": "Post-Verify Critic", "enabled": False,
     "model_profile": "", "max_tokens": 320, "temperature": 0.12, "tool_steps": 0, "instructions": ""},
]
STAGE_KINDS = {"librarian", "advisor", "diagnose", "coder", "critic"}
STARTER_BLUEPRINTS = [
    {
        "id": "balanced-react",
        "name": "Balanced ReAct Super-App",
        "description": "Librarian contracts + Architect diagnosis + 2-step Worktree ReAct coder.",
        "builtin": True,
        "settings": {"profile": "balanced", "thinking": "medium", "coder_tool_steps": 2, "librarian": True, "diagnose": True, "critic": False},
    },
    {
        "id": "fast-patch",
        "name": "Minimal Fast Patch",
        "description": "Direct 1-step ReAct coding without pre-planning calls, tuned for small 3B models.",
        "builtin": True,
        "settings": {"profile": "fast", "thinking": "low", "coder_tool_steps": 1, "librarian": False, "diagnose": False, "critic": False},
    },
    {
        "id": "tdd-refactor",
        "name": "Test-Driven Deep Refactor",
        "description": "Full compatibility advisor + 4-step worktree inspection + post-verify critic.",
        "builtin": True,
        "settings": {
            "profile": "deep", "thinking": "ultra high", "coder_tool_steps": 4,
            "librarian": True, "diagnose": True, "critic": True,
            "advisors": json.dumps([{"name": "Compatibility", "instructions": "Preserve public signatures, CLI flags, and data formats."}]),
        },
    },
    {
        "id": "security-audit",
        "name": "Strict Security Auditor",
        "description": "Boundary & injection advisor + verification critic + strict invariant checks.",
        "builtin": True,
        "settings": {
            "profile": "deep", "thinking": "high", "coder_tool_steps": 3,
            "librarian": True, "diagnose": True, "critic": True,
            "advisors": json.dumps([{"name": "Security", "instructions": "Flag path traversal, command injection, SSRF, and unchecked input bounds."}]),
        },
    },
]


def thinking_settings(level, context, budget):
    retries, candidates, output, librarian, diagnose, critic = THINKING[level]
    output = min(output, context - 928)
    index = list(THINKING).index(level)
    return dict(thinking=level, retries=retries, candidates=candidates, output=output,
                librarian=librarian, diagnose=diagnose, critic=critic,
                coder_tool_steps=min(4, max(0, index // 2)),
                budget=min(budget, context - output - 128))


def endpoint(value):
    url = urlsplit(value.strip())
    try:
        local = url.hostname == "localhost" or ipaddress.ip_address(url.hostname).is_loopback
    except ValueError:
        local = False
    if (not local or url.scheme not in ("http", "https") or url.username
            or url.password or url.fragment or url.query):
        raise ValueError("The local model URL must use a loopback address, such as http://127.0.0.1:8080/v1.")
    _ = url.port
    return value.strip().rstrip("/")


def modal_endpoint(value):
    url = urlsplit(value.strip())
    if (url.scheme != "https" or not (url.hostname or "").endswith(".modal.run")
            or url.port not in (None, 443) or url.username is not None or url.password is not None
            or url.path.rstrip("/") != "/v1" or url.query or url.fragment):
        raise ValueError("Enter the HTTPS URL of your Modal worker, ending in .modal.run/v1.")
    return value.strip().rstrip("/")


def model_key(config):
    if config.get("inference_backend") == "modal":
        token = os.getenv("LOCALNET_MODAL_TOKEN", "").strip()
        if token:
            return token
        try:
            return MODAL_PROXY_FILE.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return ""
    return os.getenv(config.get("api_key_env", "LOCALNET_MODEL_KEY"), "")


def modal_inference(config):
    if not config["modal_endpoint"]:
        raise ValueError("Set up Modal in Models before choosing it.")
    if not model_key({"inference_backend": "modal"}):
        raise ValueError("Provide a proxy token in LOCALNET_MODAL_TOKEN or .localnet/modal.proxy.")
    context = config["modal_context"]
    output = min(config["output"], context - 1024)
    return {
        **config, "endpoint": modal_endpoint(config["modal_endpoint"]),
        "model": config["modal_model"], "api_key_env": "LOCALNET_MODAL_TOKEN",
        "inference_backend": "modal", "context": context, "output": output,
        "budget": min(context - output - 128, int(context * 0.72)),
        "tokenizer": False,
    }


def modal_planner(config):
    if not config["modal_planner_endpoint"]:
        raise ValueError("Configure the Modal planner URL in Models before using Hybrid orchestrator.")
    return {**modal_inference({
        **config, "modal_endpoint": config["modal_planner_endpoint"],
        "modal_model": "qwen2.5-coder-14b", "modal_context": 8192,
    }), "grammar": True}


def validate_model_profiles(value):
    entries = json.loads(value or "[]") if isinstance(value, str) else value
    if not isinstance(entries, list) or len(entries) > 12:
        raise ValueError("Model profiles must be a list of up to 12 entries.")
    cleaned = []
    seen = set()
    for item in entries:
        if not isinstance(item, dict):
            raise ValueError("Each model profile must be an object.")
        pid = str(item.get("id", "")).strip()
        name = str(item.get("name", "")).strip()
        ep = str(item.get("endpoint", "")).strip()
        if not re.fullmatch(r"[\w.-]{1,40}", pid) or not name or len(name) > 60:
            raise ValueError("Each model profile needs a valid id and name.")
        if pid in seen:
            raise ValueError(f"Duplicate model profile id: {pid}")
        seen.add(pid)
        ep = endpoint(ep) if ep else ""
        model_name = str(item.get("model", "")).strip()[:180]
        api_key_env = str(item.get("api_key_env", "LOCALNET_MODEL_KEY")).strip()[:64] or "LOCALNET_MODEL_KEY"
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", api_key_env):
            raise ValueError("Invalid environment variable name for model profile.")
        ctx = int(item.get("context", 4096))
        if not 1024 <= ctx <= 131072:
            raise ValueError("Model profile context must be between 1024 and 131072.")
        cleaned.append({
            "id": pid, "name": name, "endpoint": ep, "model": model_name,
            "api_key_env": api_key_env, "context": ctx,
            "disable_thinking": bool(item.get("disable_thinking", True)),
        })
    return cleaned


def validate_pipeline(value):
    entries = json.loads(value or "[]") if isinstance(value, str) else value
    if not isinstance(entries, list) or len(entries) > 12:
        raise ValueError("Pipeline stages must be a list of up to 12 entries.")
    cleaned = []
    for item in entries:
        if not isinstance(item, dict):
            raise ValueError("Each pipeline stage must be an object.")
        kind = str(item.get("kind", "")).strip()
        name = str(item.get("name", "")).strip()
        sid = str(item.get("id", kind)).strip() or kind
        if kind not in STAGE_KINDS or not name or len(name) > 60 or not re.fullmatch(r"[\w.-]{1,48}", sid):
            raise ValueError("Each pipeline stage needs a supported kind, id, and name.")
        max_tokens = int(item.get("max_tokens", 512))
        if not 64 <= max_tokens <= 8192:
            raise ValueError("Stage max_tokens must be between 64 and 8192.")
        temperature = float(item.get("temperature", 0.18))
        if not 0 <= temperature <= 1.5:
            raise ValueError("Stage temperature must be between 0 and 1.5.")
        tool_steps = int(item.get("tool_steps", 0))
        if not 0 <= tool_steps <= 6:
            raise ValueError("Stage tool_steps must be between 0 and 6.")
        instructions = str(item.get("instructions", "")).strip()[:2000]
        model_profile = str(item.get("model_profile", "")).strip()[:40]
        cleaned.append({
            "id": sid, "kind": kind, "name": name, "enabled": bool(item.get("enabled", True)),
            "model_profile": model_profile, "max_tokens": max_tokens, "temperature": temperature,
            "tool_steps": tool_steps, "instructions": instructions,
        })
    return cleaned


def settings(values):
    result = deepcopy(DEFAULTS)
    for key, fallback in DEFAULTS.items():
        if key not in values:
            continue
        value = values[key]
        if key == "model_profiles":
            result[key] = validate_model_profiles(value)
            continue
        if key == "pipeline":
            result[key] = validate_pipeline(value)
            continue
        if key in RANGES:
            minimum, maximum = RANGES[key]
            if type(value) not in (float, int) or not minimum <= value <= maximum:
                raise ValueError(f"{key} must be between {minimum} and {maximum}.")
            if type(fallback) is int and value != int(value):
                raise ValueError(f"{key} must be an integer.")
            value = type(fallback)(value)
        elif type(value) is not type(fallback):
            raise ValueError(f"Invalid value for {key}.")
        elif isinstance(value, str) and (len(value) > 4000 or "\x00" in value):
            raise ValueError(f"Invalid text for {key}.")
        if key in CHOICES and value not in CHOICES[key]:
            raise ValueError(f"Unsupported choice for {key}.")
        result[key] = value
    result["endpoint"] = endpoint(result["endpoint"])
    if result["modal_endpoint"].strip():
        result["modal_endpoint"] = modal_endpoint(result["modal_endpoint"])
        if not result["modal_model"].strip():
            raise ValueError("Enter the model ID served by your Modal worker.")
    else:
        result["modal_endpoint"] = ""
    result["modal_model"] = result["modal_model"].strip()
    if result["modal_planner_endpoint"].strip():
        result["modal_planner_endpoint"] = modal_endpoint(result["modal_planner_endpoint"])
    else:
        result["modal_planner_endpoint"] = ""
    if result["budget"] + result["output"] + 128 > result["context"]:
        raise ValueError("Prompt budget, output limit, and 128 tokens of overhead must fit the context window.")
    if result["cache"] != "f16" and result["flash"] == "off":
        raise ValueError("Quantized KV cache requires Flash Attention.")
    if result["ubatch"] > result["batch"]:
        raise ValueError("Micro-batch must fit within batch size.")
    advisors(result["advisors"])
    return result


def resolve_profile(config, profile_id=""):
    if config.get("inference_backend") == "modal":
        return config
    if not profile_id:
        return config
    for profile in config.get("model_profiles", []):
        if profile["id"] == profile_id or profile["name"] == profile_id:
            merged = dict(config)
            if profile.get("endpoint"):
                merged["endpoint"] = profile["endpoint"]
            if profile.get("model"):
                merged["model"] = profile["model"]
            if profile.get("context"):
                ctx = int(profile["context"])
                merged["context"] = ctx
                merged["output"] = min(merged["output"], max(256, ctx - 512))
                merged["budget"] = max(400, min(ctx - merged["output"] - 128, int(ctx * 0.72)))
            merged["api_key_env"] = profile.get("api_key_env") or "LOCALNET_MODEL_KEY"
            merged["disable_thinking"] = profile.get("disable_thinking", config["disable_thinking"])
            return merged
    return config


def effective_pipeline(config):
    custom = config.get("pipeline") or []
    if custom:
        return deepcopy(custom)
    stages = [
        {"id": "librarian", "kind": "librarian", "name": "Librarian", "enabled": bool(config.get("librarian", True)),
         "model_profile": "", "max_tokens": 384, "temperature": 0.12, "tool_steps": 0,
         "instructions": config.get("library_instructions", "")},
    ]
    for idx, adv in enumerate(advisors(config.get("advisors", "")), 1):
        stages.append({
            "id": f"advisor-{idx}", "kind": "advisor", "name": adv["name"], "enabled": True,
            "model_profile": "", "max_tokens": 320, "temperature": 0.12, "tool_steps": 0,
            "instructions": adv["instructions"],
        })
    stages.extend([
        {"id": "diagnose", "kind": "diagnose", "name": "Architect & Diagnose", "enabled": bool(config.get("diagnose", True)),
         "model_profile": "", "max_tokens": 512, "temperature": 0.12, "tool_steps": 0,
         "instructions": config.get("diagnosis_instructions", "")},
        {"id": "coder", "kind": "coder", "name": "Worktree ReAct Coder", "enabled": True,
         "model_profile": "", "max_tokens": config.get("output", 1152), "temperature": config.get("temperature", 0.18),
         "tool_steps": config.get("coder_tool_steps", 2), "instructions": config.get("coder_instructions", "")},
        {"id": "critic", "kind": "critic", "name": "Post-Verify Critic", "enabled": bool(config.get("critic", False)),
         "model_profile": "", "max_tokens": 320, "temperature": 0.12, "tool_steps": 0,
         "instructions": config.get("critic_instructions", "")},
    ])
    return stages


def load_blueprints():
    path = DATA / "blueprints.json"
    user_entries = read_json(path) if path.exists() else []
    if not isinstance(user_entries, list):
        user_entries = []
    by_id = {entry["id"]: deepcopy(entry) for entry in STARTER_BLUEPRINTS}
    for entry in user_entries:
        if isinstance(entry, dict) and entry.get("id"):
            by_id[entry["id"]] = entry
    return list(by_id.values())


def save_blueprint(entry):
    if not isinstance(entry, dict):
        raise ValueError("Blueprint must be a JSON object.")
    bp_id = str(entry.get("id", "")).strip()
    name = str(entry.get("name", "")).strip()
    if not re.fullmatch(r"[\w.-]{1,50}", bp_id) or not name or len(name) > 80:
        raise ValueError("Blueprint needs an id (letters/digits/-/_) and name.")
    description = str(entry.get("description", "")).strip()[:240]
    cfg = entry.get("settings")
    if not isinstance(cfg, dict):
        raise ValueError("Blueprint settings must be an object.")
    path = DATA / "blueprints.json"
    existing = read_json(path) if path.exists() else []
    if not isinstance(existing, list):
        existing = []
    cleaned = [item for item in existing if isinstance(item, dict) and item.get("id") != bp_id]
    cleaned.append({"id": bp_id, "name": name, "description": description, "builtin": False, "settings": cfg})
    DATA.mkdir(parents=True, exist_ok=True)
    atomic_json(path, cleaned[:40])
    return load_blueprints()


def delete_blueprint(bp_id):
    path = DATA / "blueprints.json"
    if not path.exists():
        return load_blueprints()
    existing = read_json(path)
    if isinstance(existing, list):
        atomic_json(path, [item for item in existing if isinstance(item, dict) and item.get("id") != bp_id])
    return load_blueprints()


def advisors(value):
    entries = json.loads(value or "[]")
    if not isinstance(entries, list) or len(entries) > 4:
        raise ValueError("Custom advisors must be a JSON array with at most four entries.")
    for entry in entries:
        if (not isinstance(entry, dict) or set(entry) != {"name", "instructions"}
                or not all(isinstance(item, str) and item.strip() for item in entry.values())
                or len(entry["name"]) > 60):
            raise ValueError("Each advisor needs a name and instructions.")
    return entries


def load_settings():
    path = DATA / "settings.json"
    return settings(read_json(path)) if path.exists() else settings({})


def save_settings(values):
    result = settings(values)
    DATA.mkdir(parents=True, exist_ok=True)
    atomic_json(DATA / "settings.json", result)
    return result


def runtime_args(config):
    url = urlsplit(config["endpoint"])
    slots = int(config.get("parallel_slots", 2) or 1)
    spec = config.get("spec_decoding", "ngram-cache")
    draft = config.get("spec_draft_gguf", "")
    args = [
        config["llama"] or "llama-server", "-m", config["gguf"] or "models/model.gguf",
        "--host", url.hostname, "--port", str(url.port or (443 if url.scheme == "https" else 80)),
        "-ngl", str(config["layers"]), "-c", str(config["context"]), "-fa", config["flash"],
        "--cache-type-k", config["cache"], "--cache-type-v", config["cache"],
        "--parallel", str(slots),
        * (["--kv-unified"] if slots > 1 else []),
        "--jinja", "--reasoning-format", "deepseek",
        "--cache-reuse", "256", "--cache-idle-slots",
        "-b", str(config["batch"]), "-ub", str(config["ubatch"]),
        * (["-t", str(config["threads"])] if config["threads"] else []),
        * (["--mmproj", config["mmproj"], "--no-mmproj-offload"] if config["mmproj"] else []),
    ]
    if spec in {"ngram-cache", "ngram-simple"}:
        args.extend(["--spec-type", spec])
    elif spec == "draft" and draft:
        args.extend(["--spec-draft-model", draft, "--spec-draft-ngl", "0", "--spec-draft-n-max", "6"])
    return args


def powershell_command(args):
    return "& '" + args[0].replace("'", "''") + "' " + " ".join(
        arg if re.fullmatch(r"[\w.:-]+", arg) else "'" + arg.replace("'", "''") + "'"
        for arg in args[1:]
    )
