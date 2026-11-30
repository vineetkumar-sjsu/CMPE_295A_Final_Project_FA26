"""Knowledge base: chunking, ingestion, search (docs/plan/04 §2.10, §3.3 knowledge/search)."""

import hashlib
import re
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from am_common.errors import ApiError
from am_contracts.control_internal import KnowledgePassage
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from am_control.db import models as m
from am_control.services.core import audit, enqueue

if TYPE_CHECKING:
    from am_control.deps import AppContext

MAX_CHUNK = 800
OVERLAP = 100
EMBED_BATCH = 64
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


BODY = MAX_CHUNK - OVERLAP - 1  # room for the overlap prefix plus a newline


def _split_long(paragraph: str) -> list[str]:
    """Split one long paragraph on sentence boundaries (hard-wrap sentences > BODY)."""
    pieces: list[str] = []
    current = ""
    for sentence in _SENTENCE.split(paragraph):
        while len(sentence) > BODY:
            if current:
                pieces.append(current)
                current = ""
            pieces.append(sentence[:BODY])
            sentence = sentence[BODY:]
        if not sentence:
            continue
        candidate = f"{current} {sentence}" if current else sentence
        if len(candidate) <= BODY:
            current = candidate
        else:
            pieces.append(current)
            current = sentence
    if current:
        pieces.append(current)
    return pieces


def chunk_text(text: str) -> list[str]:
    """Chunks of ≤ 800 chars on paragraph boundaries (04 §2.10): small paragraphs are merged,
    long ones split on sentence boundaries, and every chunk after the first starts with the
    last 100 characters of the previous one."""
    normalized = text.replace("\r\n", "\n")
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", normalized) if p.strip()]
    units: list[str] = []
    for p in paragraphs:
        units.extend(_split_long(p) if len(p) > BODY else [p])
    base: list[str] = []
    current = ""
    for unit in units:
        if not current:
            current = unit
            continue
        candidate = f"{current}\n\n{unit}"
        if len(candidate) <= BODY:
            current = candidate
        else:
            base.append(current)
            current = unit
    if current:
        base.append(current)
    return [
        chunk if i == 0 else f"{base[i - 1][-OVERLAP:]}\n{chunk}" for i, chunk in enumerate(base)
    ]


async def add_document(
    session: AsyncSession,
    c: "AppContext",
    inst: m.Installation,
    filename: str,
    media_type: str,
    content: bytes,
    *,
    actor: tuple[str, str],
) -> m.KnowledgeDocument:
    sha = hashlib.sha256(content).hexdigest()
    existing = (
        await session.execute(
            select(m.KnowledgeDocument).where(
                m.KnowledgeDocument.installation_id == inst.id, m.KnowledgeDocument.sha256 == sha
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    doc_id = uuid.uuid4()
    rel = f"knowledge/{doc_id}"
    path = Path(c.settings.data_dir) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    doc = m.KnowledgeDocument(
        id=doc_id,
        installation_id=inst.id,
        tenant_id=inst.tenant_id,
        filename=filename,
        media_type=media_type,
        sha256=sha,
        size_bytes=len(content),
        storage_path=rel,
        state="processing",
    )
    session.add(doc)
    await session.flush()
    await enqueue(
        session, "process_document", {"document_id": str(doc_id)}, dedupe_key=f"doc:{doc_id}"
    )
    await audit(
        session,
        action="knowledge.upload",
        actor_type=actor[0],
        actor_id=actor[1],
        target_type="knowledge_document",
        target_id=str(doc_id),
        tenant_id=inst.tenant_id,
        details={"installation_id": str(inst.id)},
    )
    return doc


async def ingest_dataset_documents(
    session: AsyncSession, c: "AppContext", inst: m.Installation, dataset: str
) -> int:
    """Ready-to-use installs of knowledge agents get the dataset's FAQ docs (01 §6.2 step 3)."""
    try:
        docs = await c.clients.demo_saas.dataset_documents(dataset)
    except Exception as exc:
        raise ApiError(
            502, "UPSTREAM_ERROR", "Could not fetch dataset documents", {"service": "demo-saas"}
        ) from exc
    for d in docs:
        name = str(d["filename"])
        media = "text/markdown" if name.endswith(".md") else "text/plain"
        await add_document(
            session,
            c,
            inst,
            name,
            media,
            str(d["content"]).encode(),
            actor=("system", "control-api"),
        )
    return len(docs)


async def process_document(session: AsyncSession, c: "AppContext", document_id: uuid.UUID) -> None:
    doc = (
        await session.execute(
            select(m.KnowledgeDocument)
            .where(m.KnowledgeDocument.id == document_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if doc is None or doc.state == "ready":
        return
    try:
        text = (Path(c.settings.data_dir) / doc.storage_path).read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        doc.state = "failed"
        doc.error = f"cannot read document: {exc}"[:500]
        await session.commit()
        return
    chunks = chunk_text(text)
    vectors: list[list[float]] = []
    for i in range(0, len(chunks), EMBED_BATCH):
        vectors.extend(await c.clients.llm.embed(chunks[i : i + EMBED_BATCH]))
    await session.execute(delete(m.KnowledgeChunk).where(m.KnowledgeChunk.document_id == doc.id))
    if chunks:
        await session.execute(
            insert(m.KnowledgeChunk),
            [
                {
                    "id": uuid.uuid4(),
                    "document_id": doc.id,
                    "installation_id": doc.installation_id,
                    "ord": i,
                    "text": t,
                    "embedding": v,
                }
                for i, (t, v) in enumerate(zip(chunks, vectors, strict=True))
            ],
        )
    doc.state = "ready"
    doc.chunk_count = len(chunks)
    doc.error = None
    await session.commit()


async def search(
    session: AsyncSession, c: "AppContext", installation_id: uuid.UUID, query: str, top_k: int
) -> list[KnowledgePassage]:
    qvec = (await c.clients.llm.embed([query]))[0]
    distance = m.KnowledgeChunk.embedding.cosine_distance(qvec)
    rows = (
        await session.execute(
            select(m.KnowledgeChunk, m.KnowledgeDocument.filename, distance.label("d"))
            .join(m.KnowledgeDocument, m.KnowledgeDocument.id == m.KnowledgeChunk.document_id)
            .where(
                m.KnowledgeChunk.installation_id == installation_id,
                m.KnowledgeDocument.state == "ready",
            )
            .order_by(distance, m.KnowledgeChunk.id)
            .limit(top_k)
        )
    ).all()
    return [
        KnowledgePassage(
            ref=f"k{i + 1}",
            document_id=chunk.document_id,
            document_name=name,
            text=chunk.text,
            score=round(1 - float(d), 6),
        )
        for i, (chunk, name, d) in enumerate(rows)
    ]


def media_type_for(filename: str) -> str | None:
    lower = filename.lower()
    if lower.endswith(".md"):
        return "text/markdown"
    if lower.endswith(".txt"):
        return "text/plain"
    return None
