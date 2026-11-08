"""Knowledge layer: author runbooks as markdown, retrieve them with Qdrant."""

from __future__ import annotations

import re

from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

from ..config import GOOGLE_API_KEY, QDRANT_PATH, RUNBOOKS_DIR

import google.generativeai as genai

# Bind the embedding key explicitly at import: app.config loads .env first
# (whichever entry point imports it), so the key is always in place by now.
genai.configure(api_key=GOOGLE_API_KEY)

# Google AI Studio embedding model (768 dims); the API key is set at runtime.
_EMBEDDING_MODEL = "models/gemini-embedding-001"
_EMBEDDING_DIM = 768


def _embed_texts(texts: list[str], task_type: str) -> list[list[float]]:
    """Embed text with Google text-embedding-004.

    task_type: "retrieval_document" when ingesting, "retrieval_query" when asking.
    """
    genai.configure(api_key=GOOGLE_API_KEY)
    vectors = []
    for text in texts:
        response = genai.embed_content(
            model=_EMBEDDING_MODEL,
            content=text,
            task_type=task_type,
            output_dimensionality=_EMBEDDING_DIM,
        )
        vectors.append(response["embedding"])
    return vectors


class RunbookStore:
    """Chunks the org's runbooks into a local Qdrant collection and retrieves them.

    - Qdrant runs inside this process (no server); state persists to QDRANT_PATH.
    - Splits each file on its `## <section>` headers so retrieval lands on the
      exact procedure step that matters.
    """

    def __init__(self, collection_name: str = "runbooks") -> None:
        self._client = QdrantClient(path=str(QDRANT_PATH))
        self._collection_name = collection_name

    def ensure_ingested(self) -> None:
        """Index the runbooks if the store is empty (idempotent)."""
        if not self._client.collection_exists(self._collection_name):
            self.reingest()

    def reingest(self) -> int:
        """Re-index every runbook file. Call this after editing a runbook."""
        chunks: list[dict] = []
        for path in sorted(RUNBOOKS_DIR.glob("*.md")):
            text = path.read_text(encoding="utf-8")
            chunks.extend(_split_runbook(path.name, text))
        if not chunks:
            return 0

        vectors = _embed_texts(
            [chunk["text"] for chunk in chunks], task_type="retrieval_document"
        )

        if self._client.collection_exists(self._collection_name):
            self._client.delete_collection(self._collection_name)
        self._client.create_collection(
            self._collection_name,
            vectors_config=VectorParams(size=len(vectors[0]), distance=Distance.COSINE),
        )
        self._client.upsert(
            self._collection_name,
            points=[
                PointStruct(
                    id=index,
                    vector=vector,
                    payload={**chunk["meta"], "text": chunk["text"]},
                )
                for index, (chunk, vector) in enumerate(zip(chunks, vectors))
            ],
            wait=True,
        )
        return len(chunks)

    def query(self, question: str, top_k: int = 2) -> str:
        """Return the most relevant runbook chunks, formatted for the prompt."""
        vector = _embed_texts([question], task_type="retrieval_query")[0]
        hits = self._client.query_points(
            self._collection_name, query=vector, limit=top_k, with_payload=True
        ).points
        blocks = [
            f"[{hit.payload.get('runbook', '?')} — {hit.payload.get('section', '')}]\n"
            f"{hit.payload.get('text', '')}"
            for hit in hits
        ]
        return "\n\n---\n\n".join(blocks)


def _split_runbook(filename: str, text: str) -> list[dict]:
    """Split a runbook into per-section chunks, each tagged with its title."""
    runbook_id = filename.split("_")[0]                       # "RB-01_service_..." -> RB-01
    title = text.split("\n", 1)[0].lstrip("# ").strip()       # the markdown H1 line
    sections = re.split(r"(?m)^(?=## )", text)                # keep the "## X" headers

    chunks = []
    for section in sections:
        section = section.strip()
        if not section:
            continue
        header = section.split("\n", 1)[0].lstrip("#").strip()
        chunks.append(
            {
                "text": f"{title}\n\n{section}",
                "meta": {"runbook": runbook_id, "title": title, "section": header},
            }
        )
    return chunks
