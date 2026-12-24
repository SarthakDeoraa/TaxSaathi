"""Hybrid sqlite-vec + FTS5 RAG retriever with confidence gating and graceful abstention."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

import sqlite_vec

from taxsaathi.config import Settings, get_settings
from taxsaathi.rag.embeddings import EmbeddingProvider
from taxsaathi.rag.indexer import KnowledgeBaseIndexer

FTS_TOKEN_RE = re.compile(r"[a-zA-Z0-9]+")
STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "do", "does", "did", "i", "me", "my", "we",
    "you", "your", "they", "them", "to", "for", "of", "in", "on", "at", "by", "from", "with",
    "how", "what", "why", "when", "can", "will", "should", "need", "have", "has", "it", "this",
    "that", "be", "or", "and", "if", "not", "kya", "kyun", "kaise", "hai", "hain", "mera", "mujhe",
    "mein", "se", "ko", "ka", "ki", "ke", "ne", "bhi", "toh", "pe", "par", "tax", "rule", "rules",
}


@dataclass(frozen=True)
class RetrievedChunk:
    doc_id: str
    title: str
    section_heading: str
    content: str
    source_file: str
    score: float


@dataclass(frozen=True)
class RAGAnswer:
    answered: bool
    answer_text: str
    confidence: float
    escalate_to_ca: bool
    sources: list[str] = field(default_factory=list)
    chunks: list[RetrievedChunk] = field(default_factory=list)


class TaxKnowledgeRAG:
    """Grounded AY 2026-27 tax doubt resolver with zero live web search."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        kb_dir: str | Path | None = None,
        embedder: EmbeddingProvider | None = None,
        settings: Settings | None = None,
        llm_client=None,
    ) -> None:
        self.settings = settings or get_settings()
        self.db_path = Path(db_path or self.settings.vector_db_path)
        self.kb_dir = Path(kb_dir or self.settings.knowledge_base_dir)
        self.embedder = embedder or EmbeddingProvider(settings=self.settings)
        self.llm_client = llm_client
        self._ensure_indexed()

    def _ensure_indexed(self) -> None:
        if not self.db_path.exists():
            KnowledgeBaseIndexer(
                db_path=self.db_path,
                kb_dir=self.kb_dir,
                embedder=self.embedder,
                settings=self.settings,
            ).rebuild()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        return conn

    def retrieve(self, query: str, top_k: int | None = None) -> list[RetrievedChunk]:
        k = top_k or self.settings.rag_top_k
        conn = self._connect()
        try:
            # Verify stored embedding dim matches current embedder; rebuild if switched between offline/gemini
            meta_row = conn.execute("SELECT value FROM kb_meta WHERE key = 'dim'").fetchone()
            if meta_row and int(meta_row["value"]) != self.embedder.dim:
                conn.close()
                KnowledgeBaseIndexer(
                    db_path=self.db_path,
                    kb_dir=self.kb_dir,
                    embedder=self.embedder,
                    settings=self.settings,
                ).rebuild()
                conn = self._connect()

            # 1. Vector similarity via sqlite-vec (L2 distance on unit vectors: cos_sim = 1 - d^2 / 2)
            q_vec = self.embedder.embed_query(query)
            vec_rows = conn.execute(
                """
                SELECT rowid, distance
                FROM kb_vec
                WHERE embedding MATCH ? AND k = ?
                ORDER BY distance
                """,
                (sqlite_vec.serialize_float32(q_vec), max(k * 3, 6)),
            ).fetchall()

            vec_scores: dict[int, float] = {}
            for row in vec_rows:
                dist = float(row["distance"])
                cos_sim = max(0.0, 1.0 - (dist * dist) / 2.0)
                vec_scores[int(row["rowid"])] = cos_sim

            # 2. Lexical FTS5 BM25 search
            tokens = [t.lower() for t in FTS_TOKEN_RE.findall(query) if t.lower() not in STOPWORDS and len(t) >= 2]
            fts_scores: dict[int, float] = {}
            if tokens:
                fts_query = " OR ".join(f'"{t}"' for t in tokens[:10])
                fts_rows = conn.execute(
                    """
                    SELECT rowid, bm25(kb_fts, 2.5, 2.0, 3.0, 1.0) AS rank
                    FROM kb_fts
                    WHERE kb_fts MATCH ?
                    ORDER BY rank
                    LIMIT ?
                    """,
                    (fts_query, max(k * 3, 6)),
                ).fetchall()
                for row in fts_rows:
                    # bm25 returns negative values (more negative = better match)
                    raw_bm25 = abs(float(row["rank"]))
                    fts_scores[int(row["rowid"])] = min(1.0, raw_bm25 / (raw_bm25 + 2.0))

            # 3. Combine vector + lexical scores (weighted hybrid)
            candidate_ids = set(vec_scores) | set(fts_scores)
            scored: list[tuple[int, float]] = []
            for row_id in candidate_ids:
                v_s = vec_scores.get(row_id, 0.0)
                f_s = fts_scores.get(row_id, 0.0)
                if f_s > 0:
                    combined = 0.55 * v_s + 0.45 * f_s + 0.15
                else:
                    combined = 0.70 * v_s
                scored.append((row_id, min(1.0, round(combined, 4))))

            scored.sort(key=lambda item: item[1], reverse=True)
            top_ids = scored[:k]
            if not top_ids:
                return []

            results: list[RetrievedChunk] = []
            for row_id, score in top_ids:
                chunk_row = conn.execute(
                    "SELECT doc_id, title, section_heading, content, source_file FROM kb_chunks WHERE id = ?",
                    (row_id,),
                ).fetchone()
                if chunk_row:
                    results.append(
                        RetrievedChunk(
                            doc_id=chunk_row["doc_id"],
                            title=chunk_row["title"],
                            section_heading=chunk_row["section_heading"],
                            content=chunk_row["content"],
                            source_file=chunk_row["source_file"],
                            score=score,
                        )
                    )
            return results
        finally:
            conn.close()

    def answer_doubt(
        self,
        question: str,
        language: str = "en",
        min_confidence: float | None = None,
        recent_history: list[dict[str, str]] | None = None,
    ) -> RAGAnswer:
        """Retrieve curated AY 2026-27 tax guidance or gracefully abstain & flag for CA review."""
        threshold = min_confidence if min_confidence is not None else self.settings.rag_min_confidence
        chunks = self.retrieve(question)
        top_score = chunks[0].score if chunks else 0.0

        if not chunks or top_score < threshold:
            abstention = {
                "en": (
                    "I specialize in Indian gig-worker ITR-4 (Section 44AD) tax rules and don't want to guess "
                    "on this question. I've flagged it for a human Tax Expert on our review dashboard."
                ),
                "hinglish": (
                    "Main sirf gig-worker ITR-4 (Section 44AD) rules mein specialize karta hoon aur galat "
                    "guess nahi karna chahta. Maine aapka sawaal hamare Tax Expert (CA) review dashboard par flag kar diya hai."
                ),
                "hi": (
                    "मैं केवल गिग-वर्कर ITR-4 (धारा 44AD) के नियमों में सहायता करता हूँ और गलत अनुमान नहीं लगाऊँगा। "
                    "मैंने आपका सवाल हमारे टैक्स एक्सपर्ट (CA) डैशबोर्ड पर रिव्यू के लिए भेज दिया है।"
                ),
            }.get(language, "I specialize in gig-worker ITR-4 rules and have flagged this for a Tax Expert.")
            return RAGAnswer(
                answered=False,
                answer_text=abstention,
                confidence=top_score,
                escalate_to_ca=True,
                sources=[],
                chunks=chunks,
            )

        sources = list(dict.fromkeys(c.source_file for c in chunks))
        context = "\n\n---\n\n".join(f"[{c.title} — {c.section_heading}]\n{c.content}" for c in chunks)

        if self.llm_client is not None:
            synthesized = self.llm_client.synthesize_rag_answer(
                question=question,
                context=context,
                language=language,
                recent_history=recent_history,
            )
            if synthesized:
                return RAGAnswer(
                    answered=True,
                    answer_text=synthesized,
                    confidence=top_score,
                    escalate_to_ca=False,
                    sources=sources,
                    chunks=chunks,
                )

        # Deterministic grounded synthesis when offline / no LLM key
        primary = chunks[0]
        clean_lines = [ln.lstrip("# ").strip() for ln in primary.content.splitlines() if ln.strip()]
        summary = " ".join(clean_lines[:5])
        if len(summary) > 520:
            summary = summary[:517].rsplit(" ", 1)[0] + "..."
        return RAGAnswer(
            answered=True,
            answer_text=f"*{primary.title}*\n{summary}",
            confidence=top_score,
            escalate_to_ca=False,
            sources=sources,
            chunks=chunks,
        )
