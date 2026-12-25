"""PostgreSQL owns workflow checkpoints, leases, quota reservations and audit records."""

import base64
import hashlib
import hmac
import json
import secrets
from datetime import datetime
from typing import ClassVar

from cryptography.fernet import Fernet
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, UniqueConstraint, func, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def uid():
    return secrets.token_hex(16)


def canonical(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


class Vault:
    def __init__(self, key):
        self.cipher = Fernet(key)
        self.index_key = hmac.digest(base64.urlsafe_b64decode(key), b"ndr-index-v1", "sha256")

    def digest(self, *args):
        return hmac.new(self.index_key, canonical(args), hashlib.sha256).hexdigest()

    def seal(self, value):
        return self.cipher.encrypt(canonical(value))

    def open(self, value):
        return json.loads(self.cipher.decrypt(value))


class Base(DeclarativeBase):
    type_annotation_map: ClassVar = {datetime: DateTime(timezone=True)}


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[str] = mapped_column(primary_key=True)
    credential: Mapped[bytes]
    paused: Mapped[bool] = mapped_column(server_default="false")
    page: Mapped[int] = mapped_column(default=1)
    cooldown: Mapped[datetime | None]
    transient_errors: Mapped[int] = mapped_column(server_default="0")
    probe_after: Mapped[datetime | None]


class Reservation(Base):
    __tablename__ = "reservations"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    at: Mapped[datetime]
    scan: Mapped[bool]
    __table_args__ = (Index("ix_quota", "tenant", "at"),)


class Shipment(Base):
    __tablename__ = "shipments"
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    tenant: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    awb: Mapped[str]
    recipient: Mapped[str]
    current_event: Mapped[str | None]
    eligible_at: Mapped[datetime | None]
    demo_state: Mapped[bytes | None]
    __table_args__ = (
        UniqueConstraint("tenant", "awb"),
        Index("ix_recipient", "tenant", "recipient"),
    )


class Suppression(Base):
    __tablename__ = "suppressions"
    tenant: Mapped[str] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    recipient: Mapped[str] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(server_default=func.now())


class Case(Base):
    __tablename__ = "ndr_cases"
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    shipment: Mapped[str] = mapped_column(ForeignKey("shipments.id"), index=True)
    event: Mapped[str]
    brand: Mapped[str]
    reason: Mapped[str]
    failed_at: Mapped[datetime]
    state: Mapped[str] = mapped_column(default="received")
    proposal: Mapped[bytes | None]
    revision: Mapped[int] = mapped_column(default=0)
    language: Mapped[str] = mapped_column(server_default="en")
    pinned: Mapped[bool] = mapped_column(server_default="false")
    memory: Mapped[bytes | None]
    turn_no: Mapped[int] = mapped_column(server_default="0")
    question: Mapped[str | None]
    clarifications: Mapped[int] = mapped_column(server_default="0")
    reminder: Mapped[datetime | None] = mapped_column(index=True)
    reminded: Mapped[bool] = mapped_column(server_default="false")
    deadline: Mapped[datetime | None] = mapped_column(index=True)
    amendments: Mapped[int] = mapped_column(server_default="0")
    committed: Mapped[bytes | None]
    owner: Mapped[str | None]
    __table_args__ = (UniqueConstraint("shipment", "event"),)


class Write(Base):
    __tablename__ = "outbox"
    key: Mapped[str] = mapped_column(primary_key=True)
    case: Mapped[str] = mapped_column(ForeignKey("ndr_cases.id"))
    revision: Mapped[int]
    action: Mapped[str]
    body: Mapped[bytes]
    state: Mapped[str] = mapped_column(default="pending")
    tries: Mapped[int] = mapped_column(default=0)
    failures: Mapped[int] = mapped_column(default=0)
    due: Mapped[datetime] = mapped_column(server_default=func.now())
    lease: Mapped[str | None]
    expires: Mapped[datetime | None]
    baseline: Mapped[str | None]
    evidence: Mapped[str | None]
    __table_args__ = (
        UniqueConstraint("case", "revision"),
        CheckConstraint("state IN ('pending','sent','confirmed','review','rejected','cancelled')"),
        CheckConstraint("tries BETWEEN 0 AND 3"),
        Index("ix_pending", "due", postgresql_where=text("state IN ('pending','sent')")),
    )


class Audit(Base):
    __tablename__ = "timeline"
    id: Mapped[int] = mapped_column(primary_key=True)
    case: Mapped[str] = mapped_column(ForeignKey("ndr_cases.id"), index=True)
    at: Mapped[datetime] = mapped_column(server_default=func.clock_timestamp())
    step: Mapped[str]
    revision: Mapped[int]
    attempt: Mapped[int] = mapped_column(default=0)


def record(session, case, step, write=None):
    session.add(
        Audit(
            case=case.id,
            step=step,
            revision=write.revision if write else case.revision,
            attempt=write.tries if write else 0,
        )
    )


def connect(url):
    engine = create_async_engine(
        url, pool_size=3, max_overflow=0, pool_timeout=5, pool_pre_ping=True, hide_parameters=True
    )
    return engine, async_sessionmaker(engine, expire_on_commit=False)


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    case: Mapped[str] = mapped_column(ForeignKey("ndr_cases.id"), index=True)
    at: Mapped[datetime] = mapped_column(server_default=func.clock_timestamp())
    turn: Mapped[int]
    role: Mapped[str]
    content: Mapped[bytes]
    client_id: Mapped[str | None]
    route: Mapped[str]
    __table_args__ = (
        UniqueConstraint("case", "turn", "role"),
        UniqueConstraint("case", "client_id", name="uq_client_turn"),
    )


class Feedback(Base):
    __tablename__ = "feedback"
    case: Mapped[str] = mapped_column(
        ForeignKey("ndr_cases.id", ondelete="CASCADE"), primary_key=True
    )
    stars: Mapped[int]
    comment: Mapped[bytes]
    created: Mapped[datetime] = mapped_column(server_default=func.now())
    due: Mapped[datetime] = mapped_column(index=True)
    sentiment: Mapped[str | None]
    issue: Mapped[str | None]
    source: Mapped[str | None]
    __table_args__ = (CheckConstraint("stars BETWEEN 1 AND 5"),)
