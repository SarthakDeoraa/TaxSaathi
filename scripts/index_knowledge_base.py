"""CLI script to index knowledge_base/ay_2026_27/ into the embedded sqlite-vec + FTS5 database."""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

from taxsaathi.config import get_settings
from taxsaathi.rag.indexer import KnowledgeBaseIndexer, compute_corpus_hash


def _needs_rebuild(db_path: Path, expected_provider: str, expected_dim: int, expected_hash: str) -> bool:
    if not db_path.exists():
        return True
    try:
        conn = sqlite3.connect(str(db_path))
        rows = dict(conn.execute("SELECT key, value FROM kb_meta").fetchall())
        conn.close()
        return (
            rows.get("provider") != expected_provider
            or int(rows.get("dim", "0")) != expected_dim
            or rows.get("corpus_hash") != expected_hash
        )
    except Exception:
        return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Build or refresh the TaxSaathi AY 2026-27 VectorDB.")
    parser.add_argument(
        "--if-needed",
        action="store_true",
        help="Only rebuild if VectorDB is missing, embedding provider changed, or markdown guides were edited.",
    )
    args = parser.parse_args()

    settings = get_settings()
    settings.ensure_dirs()
    indexer = KnowledgeBaseIndexer(settings=settings)
    expected_provider = "gemini" if indexer.embedder.use_gemini else "offline"
    expected_hash = compute_corpus_hash(indexer.kb_dir)

    if args.if_needed and not _needs_rebuild(indexer.db_path, expected_provider, indexer.embedder.dim, expected_hash):
        print(
            f"VectorDB already up-to-date at {indexer.db_path} "
            f"(provider={expected_provider}, dim={indexer.embedder.dim}, hash={expected_hash}). Skipping rebuild."
        )
        return

    count = indexer.rebuild()
    print(
        f"Indexed {count} chunks from {indexer.kb_dir} into {indexer.db_path} "
        f"(provider={expected_provider}, dim={indexer.embedder.dim}, hash={expected_hash})"
    )


if __name__ == "__main__":
    main()
