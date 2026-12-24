"""Scenario-structured Markdown indexer into embedded sqlite-vec + FTS5 store."""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import sqlite_vec

from taxsaathi.config import Settings, get_settings
from taxsaathi.rag.embeddings import EmbeddingProvider


def compute_corpus_hash(kb_dir: Path) -> str:
    """Compute a deterministic SHA-256 hash over all curated markdown files."""
    hasher = hashlib.sha256()
    for path in sorted(kb_dir.glob("*.md")):
        hasher.update(path.name.encode("utf-8"))
        hasher.update(b"\x00")
        hasher.update(path.read_bytes())
        hasher.update(b"\x00")
    return hasher.hexdigest()[:16]


@dataclass(frozen=True)
class KnowledgeChunk:
    doc_id: str
    title: str
    assessment_year: str
    keywords: str
    section_heading: str
    content: str
    source_file: str


def _parse_frontmatter(raw: str) -> tuple[dict[str, str], str]:
    meta: dict[str, str] = {}
    if not raw.startswith("---"):
        return meta, raw
    parts = raw.split("---", 2)
    if len(parts) < 3:
        return meta, raw
    for line in parts[1].strip().splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta, parts[2].strip()


def _chunk_markdown(path: Path) -> list[KnowledgeChunk]:
    raw = path.read_text(encoding="utf-8")
    meta, body = _parse_frontmatter(raw)
    doc_id = meta.get("id", path.stem)
    title = meta.get("title", path.stem.replace("-", " ").title())
    ay = meta.get("assessment_year", "2026-27")
    keywords = meta.get("keywords", "")

    chunks: list[KnowledgeChunk] = []
    current_heading = title
    current_lines: list[str] = []

    for line in body.splitlines():
        if line.startswith("## "):
            if current_lines:
                text = "\n".join(current_lines).strip()
                if len(text) > 30:
                    chunks.append(
                        KnowledgeChunk(
                            doc_id=doc_id,
                            title=title,
                            assessment_year=ay,
                            keywords=keywords,
                            section_heading=current_heading,
                            content=text,
                            source_file=path.name,
                        )
                    )
            current_heading = line.lstrip("# ").strip()
            current_lines = [line]
        else:
            current_lines.append(line)

    if current_lines:
        text = "\n".join(current_lines).strip()
        if len(text) > 30:
            chunks.append(
                KnowledgeChunk(
                    doc_id=doc_id,
                    title=title,
                    assessment_year=ay,
                    keywords=keywords,
                    section_heading=current_heading,
                    content=text,
                    source_file=path.name,
                )
            )
    return chunks


class KnowledgeBaseIndexer:
    """Indexes curated AY 2026-27 markdown documents into SQLite (sqlite-vec + FTS5)."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        kb_dir: str | Path | None = None,
        embedder: EmbeddingProvider | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.db_path = Path(db_path or self.settings.vector_db_path)
        self.kb_dir = Path(kb_dir or self.settings.knowledge_base_dir)
        self.embedder = embedder or EmbeddingProvider(settings=self.settings)

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path))
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        return conn

    def rebuild(self) -> int:
        """Rebuild the entire vector + FTS5 index from markdown files."""
        md_files = sorted(self.kb_dir.glob("*.md"))
        all_chunks: list[KnowledgeChunk] = []
        for path in md_files:
            all_chunks.extend(_chunk_markdown(path))

        texts_to_embed = [
            f"{c.title}\n{c.section_heading}\nKeywords: {c.keywords}\n{c.content}" for c in all_chunks
        ]
        vectors = self.embedder.embed_texts(texts_to_embed) if texts_to_embed else []

        conn = self._connect()
        try:
            conn.executescript(
                f"""
                DROP TABLE IF EXISTS kb_meta;
                DROP TABLE IF EXISTS kb_chunks;
                DROP TABLE IF EXISTS kb_fts;
                DROP TABLE IF EXISTS kb_vec;

                CREATE TABLE kb_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE kb_chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    doc_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    assessment_year TEXT NOT NULL,
                    keywords TEXT NOT NULL,
                    section_heading TEXT NOT NULL,
                    content TEXT NOT NULL,
                    source_file TEXT NOT NULL
                );

                CREATE VIRTUAL TABLE kb_fts USING fts5(
                    title,
                    section_heading,
                    keywords,
                    content,
                    content='kb_chunks',
                    content_rowid='id'
                );

                CREATE VIRTUAL TABLE kb_vec USING vec0(
                    embedding float[{self.embedder.dim}]
                );
                """
            )
            conn.execute("INSERT INTO kb_meta(key, value) VALUES ('dim', ?)", (str(self.embedder.dim),))
            conn.execute(
                "INSERT INTO kb_meta(key, value) VALUES ('provider', ?)",
                ("gemini" if self.embedder.use_gemini else "offline",),
            )
            conn.execute(
                "INSERT INTO kb_meta(key, value) VALUES ('corpus_hash', ?)",
                (compute_corpus_hash(self.kb_dir),),
            )

            for chunk, vec in zip(all_chunks, vectors, strict=True):
                cur = conn.execute(
                    """
                    INSERT INTO kb_chunks(doc_id, title, assessment_year, keywords, section_heading, content, source_file)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        chunk.doc_id,
                        chunk.title,
                        chunk.assessment_year,
                        chunk.keywords,
                        chunk.section_heading,
                        chunk.content,
                        chunk.source_file,
                    ),
                )
                row_id = cur.lastrowid
                conn.execute(
                    "INSERT INTO kb_fts(rowid, title, section_heading, keywords, content) VALUES (?, ?, ?, ?, ?)",
                    (row_id, chunk.title, chunk.section_heading, chunk.keywords, chunk.content),
                )
                conn.execute(
                    "INSERT INTO kb_vec(rowid, embedding) VALUES (?, ?)",
                    (row_id, sqlite_vec.serialize_float32(vec)),
                )
            conn.commit()
        finally:
            conn.close()

        return len(all_chunks)
