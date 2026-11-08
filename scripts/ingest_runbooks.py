"""One-off script: index app/knowledge/runbooks/*.md into the local Qdrant store.

Run after editing/introducing runbooks:
    python scripts/ingest_runbooks.py
(The server also auto-ingests on startup if the store is empty.)
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.knowledge.store import RunbookStore  # noqa: E402
from app.config import require_embedding_key  # noqa: E402


def main() -> None:
    require_embedding_key()  # clear error message if the Google key is missing
    chunk_count = RunbookStore().reingest()
    print(f"Indexed {chunk_count} runbook sections into the Qdrant store.")


if __name__ == "__main__":
    main()
