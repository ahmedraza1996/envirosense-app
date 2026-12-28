"""Settings of the agents, the tool server and the gateway.

The language model is any OpenAI-compatible chat-completions endpoint (our GPUStack server, vLLM, SGLang, Ollama, LM Studio, OpenRouter
or OpenAI itself). Its URL, key and model names come from app/.env (see .env.example), which is git-ignored and readable only by its owner; a variable already set in the environment
wins. The shared secret that signs agent tokens and agent cards is derived from the application's own secret (api/auth.py), so there is no second secret
to manage.
"""
import hashlib
import hmac
import os
from pathlib import Path

APP = Path(__file__).resolve().parents[2]
ENV_FILE = Path(os.environ.get("ENVIROSENSE_AGENT_ENV", APP / ".env"))

AGENT_PORTS = {"report_drafter": 8101, "incident_investigator": 8102, "audit_assistant": 8103, "risk_identifier": 8105, "risk_assessor": 8106, "compliance_analyst": 8107}
TOOL_PORT = 8104
TEMPLATE_PORT = 8108      # one service hosts every agent made from the template, each under /a/<key>
HOST = "127.0.0.1"


def _load_env_file(path: Path = ENV_FILE) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:   # no inline comments: a key may contain '#'
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env_file()


def llm_base_url() -> str:
    """OpenAI-compatible base URL, ending in /v1. GPUSTACK_BASE_URL is the older name and still works."""
    return os.environ.get("LLM_BASE_URL") or os.environ.get("GPUSTACK_BASE_URL", "")


def llm_api_key() -> str:
    return os.environ.get("LLM_API_KEY") or os.environ.get("GPUSTACK_API_KEY", "")


def llm_provider() -> str:
    """A label for traces and the run ledger only (gpustack, openai, vllm, ollama ...)."""
    return os.environ.get("LLM_PROVIDER", "gpustack" if os.environ.get("GPUSTACK_BASE_URL") and not os.environ.get("LLM_BASE_URL") else "openai-compatible")


LLM_FLAVOURS = ("vllm", "openai", "basic")


def llm_flavour() -> str:
    """Which optional request fields the server accepts.
    vllm   (default; GPUStack, vLLM, SGLang): max_tokens, reasoning_effort and chat_template_kwargs to switch a model's thinking off.
    openai (api.openai.com and other strict servers): max_completion_tokens; reasoning_effort only with LLM_REASONING=1; no chat_template_kwargs.
    basic  (Ollama, LM Studio, OpenRouter and most others): standard fields only (max_tokens), no reasoning or thinking switches."""
    v = os.environ.get("LLM_FLAVOUR", "vllm").strip().lower()
    return v if v in LLM_FLAVOURS else "vllm"


def llm_reasoning() -> bool:
    """Send reasoning_effort? On by default for the vllm flavour, off otherwise unless LLM_REASONING=1 (OpenAI o-series and gpt-5 models)."""
    v = os.environ.get("LLM_REASONING")
    return llm_flavour() == "vllm" if v is None else v.strip() == "1"


gpu_base_url, gpu_api_key = llm_base_url, llm_api_key      # older names, kept for scripts that import them


def main_model() -> str:
    return os.environ.get("MODEL_NAME", "qwen3.8-27b")


def fast_model() -> str:
    return os.environ.get("AGENT_MODEL_FAST", "qwen3.5-9b")


def guard_model() -> str:
    return os.environ.get("GUARD_MODEL", "gpt-oss-safeguard-20b")


def agent_url(key: str) -> str:
    if key in AGENT_PORTS:
        return f"http://{HOST}:{AGENT_PORTS[key]}"
    return f"http://{HOST}:{TEMPLATE_PORT}/a/{key}"


def tool_url() -> str:
    return os.environ.get("ENVIROSENSE_TOOL_URL", f"http://{HOST}:{TOOL_PORT}/mcp")


def otlp_endpoint() -> str | None:
    """Traces go to a local OTLP/HTTP receiver (Jaeger) when one is configured; otherwise they are not exported."""
    return os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT") or None


SECRET_FILE = APP.parent / "runs" / "app" / "auth" / "secret.key"     # the same file api/auth.py uses (read here so agents need not import torch)


def _app_secret() -> bytes:
    env = os.environ.get("ENVIROSENSE_SECRET_KEY")
    if env:
        return bytes.fromhex(env)
    if not SECRET_FILE.exists():
        import secrets as _s
        SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
        SECRET_FILE.write_bytes(_s.token_bytes(32))
        os.chmod(SECRET_FILE, 0o600)
    return SECRET_FILE.read_bytes()


def secret() -> bytes:
    """Key for pseudonyms (tool server only): HMAC of the application secret, so it never equals the session key."""
    return hmac.new(_app_secret(), b"envirosense-agents-v1", hashlib.sha256).digest()


SIGNING_KEY = APP.parent / "runs" / "app" / "auth" / "agents_ed25519.pem"      # private: the gateway signs agent tokens and agent cards
VERIFY_KEY = APP.parent / "runs" / "app" / "auth" / "agents_ed25519.pub"       # public: agents and the tool server only verify


def signing_key():
    """The gateway's Ed25519 private key, created on first use (owner-only file). Agents never need it."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519
    if not SIGNING_KEY.exists():
        SIGNING_KEY.parent.mkdir(parents=True, exist_ok=True)
        k = ed25519.Ed25519PrivateKey.generate()
        SIGNING_KEY.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        os.chmod(SIGNING_KEY, 0o600)
        VERIFY_KEY.write_bytes(k.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    return serialization.load_pem_private_key(SIGNING_KEY.read_bytes(), password=None)


def verify_key():
    from cryptography.hazmat.primitives import serialization
    if not VERIFY_KEY.exists():
        signing_key()
    return serialization.load_pem_public_key(VERIFY_KEY.read_bytes())
