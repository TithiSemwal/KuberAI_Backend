import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from sqlalchemy import (
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id = Column(String(64), primary_key=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    ledger_entries = relationship("LedgerEntry", back_populates="user")
    sips = relationship("SIPMandate", back_populates="user")


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String(64), ForeignKey("users.id"), nullable=False, index=True)
    tx_type = Column(String(24), nullable=False)  # ONE_TIME | SIP_INSTALMENT
    sip_id = Column(String(36), ForeignKey("sip_mandates.id"), nullable=True, index=True)
    instalment_number = Column(Integer, nullable=True)

    # Exact financial types: INR -> 2 decimal places, Gold grams -> 4 decimal places
    amount_inr = Column(Numeric(14, 2), nullable=False)
    rate_per_gram_inr = Column(Numeric(14, 2), nullable=False)
    gold_grams = Column(Numeric(14, 4), nullable=False)
    status = Column(String(24), default="CONFIRMED", nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    user = relationship("User", back_populates="ledger_entries")

    __table_args__ = (
        UniqueConstraint("sip_id", "instalment_number", name="uq_sip_instalment_once"),
    )


class SIPMandate(Base):
    __tablename__ = "sip_mandates"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String(64), ForeignKey("users.id"), nullable=False, index=True)
    amount_inr = Column(Numeric(14, 2), nullable=False)
    frequency = Column(String(16), nullable=False)  # DAILY | WEEKLY | MONTHLY
    anchor_day = Column(Integer, nullable=True)  # e.g. 31 for monthly on the 31st
    start_date = Column(Date, nullable=False)
    next_run_date = Column(Date, nullable=False)
    instalments_executed = Column(Integer, default=0, nullable=False)
    status = Column(String(16), default="ACTIVE", nullable=False)  # ACTIVE | PAUSED | CANCELLED
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    user = relationship("User", back_populates="sips")


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(64), nullable=False, index=True)
    idempotency_key = Column(String(128), nullable=False)
    endpoint = Column(String(64), nullable=False)
    request_fingerprint = Column(String(64), nullable=False)
    response_json = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "user_id", "endpoint", "idempotency_key", name="uq_user_endpoint_idempotency"
        ),
    )