"""SQLAlchemy 2.0 database engine and session factory (SQLite WAL default, PostgreSQL-ready)."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


class Database:
    """Thin database wrapper supporting SQLite (WAL mode) and PostgreSQL."""

    def __init__(self, database_url: str) -> None:
        is_sqlite = database_url.startswith("sqlite")
        connect_args = {"check_same_thread": False} if is_sqlite else {}
        self.engine = create_engine(
            database_url,
            connect_args=connect_args,
            pool_pre_ping=not is_sqlite,
            future=True,
        )

        if is_sqlite:
            @event.listens_for(self.engine, "connect")
            def _configure_sqlite(dbapi_conn, _connection_record) -> None:
                cursor = dbapi_conn.cursor()
                cursor.execute("PRAGMA journal_mode=WAL;")
                cursor.execute("PRAGMA synchronous=NORMAL;")
                cursor.execute("PRAGMA busy_timeout=5000;")
                cursor.execute("PRAGMA foreign_keys=ON;")
                cursor.close()

        self.session_factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )

    def create_tables(self) -> None:
        Base.metadata.create_all(self.engine)
        self._ensure_schema_columns()

    def _ensure_schema_columns(self) -> None:
        """Idempotently add new columns to existing SQLite/Postgres volumes without data loss."""
        inspector = inspect(self.engine)
        for table_name in ("escalation_cases", "export_records"):
            if not inspector.has_table(table_name):
                continue
            cols = {c["name"] for c in inspector.get_columns(table_name)}
            if "phone_hash" not in cols:
                with self.engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN phone_hash VARCHAR(64) DEFAULT ''"))

    @contextmanager
    def session(self) -> Generator[Session, None, None]:
        db = self.session_factory()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
