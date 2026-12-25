"""Persisted SQLAlchemy models for FSM sessions, escalations, exports, reminders, and idempotency."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from taxsaathi.db.database import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


class UserSession(Base):
    __tablename__ = "user_sessions"

    phone_number: Mapped[str] = mapped_column(String(32), primary_key=True)
    state: Mapped[str] = mapped_column(String(64), default="STATE_READINESS_AND_CONSENT")
    sub_step: Mapped[str] = mapped_column(String(64), default="GREET_LANGUAGE")
    language: Mapped[str] = mapped_column(String(16), default="en")
    consent_given: Mapped[bool] = mapped_column(Boolean, default=False)
    data_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class ProcessedWebhook(Base):
    __tablename__ = "processed_webhooks"

    wamid: Mapped[str] = mapped_column(String(128), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class EscalationCase(Base):
    __tablename__ = "escalation_cases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    phone_hash: Mapped[str] = mapped_column(String(64), default="", index=True)
    phone_masked: Mapped[str] = mapped_column(String(32))
    case_type: Mapped[str] = mapped_column(String(32))  # ITR3_COMPLEX | AIS_MISMATCH | TAX_DOUBT
    summary: Mapped[str] = mapped_column(Text)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(16), default="OPEN")  # OPEN | RESOLVED
    resolution_note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ExportRecord(Base):
    __tablename__ = "export_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    token: Mapped[str] = mapped_column(String(256), unique=True, index=True)
    phone_hash: Mapped[str] = mapped_column(String(64), default="", index=True)
    phone_masked: Mapped[str] = mapped_column(String(32))
    pan_masked: Mapped[str] = mapped_column(String(16))
    assessment_year: Mapped[str] = mapped_column(String(16), default="2026-27")
    eri_mode: Mapped[str] = mapped_column(String(24), default="json_export")
    json_path: Mapped[str] = mapped_column(Text, default="")
    pdf_path: Mapped[str] = mapped_column(Text, default="")
    refund_due: Mapped[int] = mapped_column(Integer, default=0)
    acknowledgement_no: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ReminderOptIn(Base):
    __tablename__ = "reminder_opt_ins"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    phone_number: Mapped[str] = mapped_column(String(32), index=True)
    reminder_type: Mapped[str] = mapped_column(String(64))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    phone_hash: Mapped[str] = mapped_column(String(64), index=True)
    event_type: Mapped[str] = mapped_column(String(64))
    state_before: Mapped[str] = mapped_column(String(64), default="")
    state_after: Mapped[str] = mapped_column(String(64), default="")
    intent: Mapped[str] = mapped_column(String(32), default="")
    details_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
