"""Central configuration: environment variables + the org's service inventory."""

import os
from pathlib import Path

from dotenv import load_dotenv

# Project root: this file lives in <root>/app/config.py
ROOT_DIR = Path(__file__).resolve().parents[1]

# Load .env when the app starts — the API key is set at runtime, never hardcoded.
load_dotenv(ROOT_DIR / ".env")

# --- LLM (OpenAI-compatible endpoint; defaults to Groq) ----------------------
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "openai/gpt-oss-120b")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")

# --- Embeddings (Google AI Studio; used for runbook retrieval) ---------------
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY", "")

# --- Paths -------------------------------------------------------------------
KNOWLEDGE_DIR = Path(__file__).resolve().parent / "knowledge"
RUNBOOKS_DIR = KNOWLEDGE_DIR / "runbooks"
# Local Qdrant store (no server); override the location via the QDRANT_PATH env var.
QDRANT_PATH = Path(os.getenv("QDRANT_PATH", str(KNOWLEDGE_DIR / "qdrant_data")))
STATIC_DIR = Path(__file__).resolve().parent / "static"

# --- Org service inventory (deterministic part of the agent's world) ---------
# Any action naming a service NOT in this registry is rejected before the LLM sees it.
SERVICES = (
    "payments-api",
    "auth-service",
    "user-db",
    "storage-node-1",
    "edge-gateway",
    "forecast-api",
    "reporting-svc",
    "search-service",
    "mail-relay",
)


def require_llm_key() -> None:
    """Fail fast with a clear message if the API key was not provided."""
    if not LLM_API_KEY:
        raise RuntimeError(
            "LLM_API_KEY is not set. Copy .env.example to .env and paste your Groq "
            "key, or set it in the shell before running:  "
            "Windows PowerShell:  $env:LLM_API_KEY='<your key>'   |   "
            "bash:  export LLM_API_KEY='<your key>'"
        )


def require_embedding_key() -> None:
    """Fail fast with a clear message if the Google embedding key is missing."""
    if not GOOGLE_API_KEY:
        raise RuntimeError(
            "GOOGLE_API_KEY is not set. Create a free key at "
            "https://aistudio.google.com/apikey, put it in .env "
            "(GOOGLE_API_KEY=...), or set it in the shell before running."
        )
