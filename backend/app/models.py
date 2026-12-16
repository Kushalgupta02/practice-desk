"""Normalized multi-tenant SQLAlchemy ORM schema for Practice Desk."""

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    firm_memberships: Mapped[List["FirmMembership"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    client_assignments: Mapped[List["ClientAssignment"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class Firm(Base):
    __tablename__ = "firms"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(120), unique=True, index=True, nullable=False)
    created_by_user_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    memberships: Mapped[List["FirmMembership"]] = relationship(back_populates="firm", cascade="all, delete-orphan")
    workspaces: Mapped[List["ClientWorkspace"]] = relationship(back_populates="firm", cascade="all, delete-orphan")


class FirmMembership(Base):
    __tablename__ = "firm_memberships"
    __table_args__ = (UniqueConstraint("firm_id", "user_id", name="uq_firm_user_membership"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    firm_id: Mapped[str] = mapped_column(String(36), ForeignKey("firms.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False)  # owner | admin | accountant | client_user
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    firm: Mapped["Firm"] = relationship(back_populates="memberships")
    user: Mapped["User"] = relationship(back_populates="firm_memberships")


class ClientWorkspace(Base):
    __tablename__ = "client_workspaces"
    __table_args__ = (UniqueConstraint("firm_id", "name", name="uq_firm_workspace_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    firm_id: Mapped[str] = mapped_column(String(36), ForeignKey("firms.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    index_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    firm: Mapped["Firm"] = relationship(back_populates="workspaces")
    assignments: Mapped[List["ClientAssignment"]] = relationship(
        back_populates="workspace", cascade="all, delete-orphan"
    )
    documents: Mapped[List["Document"]] = relationship(back_populates="workspace", cascade="all, delete-orphan")


class ClientAssignment(Base):
    __tablename__ = "client_assignments"
    __table_args__ = (UniqueConstraint("client_workspace_id", "user_id", name="uq_workspace_user_assignment"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    firm_id: Mapped[str] = mapped_column(String(36), ForeignKey("firms.id", ondelete="CASCADE"), index=True)
    client_workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("client_workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    assignment_role: Mapped[str] = mapped_column(String(32), default="accountant", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    workspace: Mapped["ClientWorkspace"] = relationship(back_populates="assignments")
    user: Mapped["User"] = relationship(back_populates="client_assignments")


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("client_workspace_id", "sha256", name="uq_workspace_document_sha256"),
        Index("ix_doc_firm_ws_status", "firm_id", "client_workspace_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    firm_id: Mapped[str] = mapped_column(String(36), ForeignKey("firms.id", ondelete="CASCADE"), index=True)
    client_workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("client_workspaces.id", ondelete="CASCADE"), index=True
    )
    uploaded_by_user_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("users.id"), nullable=True)

    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(120), nullable=False)
    file_extension: Mapped[str] = mapped_column(String(16), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)

    document_type: Mapped[str] = mapped_column(String(64), default="unknown", nullable=False)
    page_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="QUEUED", nullable=False)
    stage: Mapped[str] = mapped_column(String(32), default="UPLOADED", nullable=False)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error_stage: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    duplicate_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )
    ready_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    workspace: Mapped["ClientWorkspace"] = relationship(back_populates="documents")
    jobs: Mapped[List["DocumentJob"]] = relationship(back_populates="document", cascade="all, delete-orphan")
    pages: Mapped[List["DocumentPage"]] = relationship(back_populates="document", cascade="all, delete-orphan")
    extracted_fields: Mapped[List["ExtractedField"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )
    structured_invoice: Mapped[Optional["StructuredInvoice"]] = relationship(
        back_populates="document", cascade="all, delete-orphan", uselist=False
    )
    chunks: Mapped[List["DocumentChunk"]] = relationship(back_populates="document", cascade="all, delete-orphan")


class DocumentJob(Base):
    __tablename__ = "document_jobs"
    __table_args__ = (Index("ix_job_firm_ws_status", "firm_id", "client_workspace_id", "status"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    firm_id: Mapped[str] = mapped_column(String(36), ForeignKey("firms.id", ondelete="CASCADE"), index=True)
    client_workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("client_workspaces.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[str] = mapped_column(String(36), ForeignKey("documents.id", ondelete="CASCADE"), index=True)

    status: Mapped[str] = mapped_column(String(32), default="QUEUED", nullable=False)
    stage: Mapped[str] = mapped_column(String(32), default="UPLOADED", nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_retries: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    simulate_transient_failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    extraction_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    ocr_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    indexing_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    next_retry_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    document: Mapped["Document"] = relationship(back_populates="jobs")


class DocumentPage(Base):
    __tablename__ = "document_pages"
    __table_args__ = (UniqueConstraint("document_id", "page_number", name="uq_doc_page_num"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    firm_id: Mapped[str] = mapped_column(String(36), ForeignKey("firms.id", ondelete="CASCADE"), index=True)
    client_workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("client_workspaces.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[str] = mapped_column(String(36), ForeignKey("documents.id", ondelete="CASCADE"), index=True)

    page_number: Mapped[int] = mapped_column(Integer, nullable=False)  # 1-based
    extraction_method: Mapped[str] = mapped_column(String(32), nullable=False)
    applied_rotation_deg: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    deskew_angle_deg: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    avg_confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    page_width: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    page_height: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    rendered_image_key: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)

    transcription_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    blocks_json: Mapped[List[Dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    tables_json: Mapped[List[Dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)

    document: Mapped["Document"] = relationship(back_populates="pages")


class ExtractedField(Base):
    __tablename__ = "extracted_fields"
    __table_args__ = (Index("ix_field_doc_cat", "document_id", "category"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    firm_id: Mapped[str] = mapped_column(String(36), ForeignKey("firms.id", ondelete="CASCADE"), index=True)
    client_workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("client_workspaces.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[str] = mapped_column(String(36), ForeignKey("documents.id", ondelete="CASCADE"), index=True)

    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)  # field|entity|warning|ambiguous_region|handwritten_note
    field_name: Mapped[str] = mapped_column(String(120), nullable=False)
    field_value: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    severity: Mapped[str] = mapped_column(String(24), default="info", nullable=False)
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    extraction_method: Mapped[str] = mapped_column(String(32), nullable=False)
    bbox_json: Mapped[Optional[List[float]]] = mapped_column(JSON, nullable=True)
    source_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    document: Mapped["Document"] = relationship(back_populates="extracted_fields")


class StructuredInvoice(Base):
    __tablename__ = "structured_invoices"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    firm_id: Mapped[str] = mapped_column(String(36), ForeignKey("firms.id", ondelete="CASCADE"), index=True)
    client_workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("client_workspaces.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), unique=True, index=True
    )

    doc_kind: Mapped[str] = mapped_column(String(32), default="invoice", nullable=False)  # invoice | credit_note
    vendor_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    vendor_gstin: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    buyer_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    buyer_gstin: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    manufacturer_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    manufacturer_gstin: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    invoice_number: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    original_invoice_ref: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    invoice_date: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    currency: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)

    subtotal_amount: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    tax_amount: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    total_amount: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    computed_line_sum: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    has_total_mismatch: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    mismatch_details: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    provenance_json: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    document: Mapped["Document"] = relationship(back_populates="structured_invoice")
    line_items: Mapped[List["InvoiceLineItem"]] = relationship(
        back_populates="invoice", cascade="all, delete-orphan", order_by="InvoiceLineItem.line_index"
    )


class InvoiceLineItem(Base):
    __tablename__ = "invoice_line_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    firm_id: Mapped[str] = mapped_column(String(36), ForeignKey("firms.id", ondelete="CASCADE"), index=True)
    client_workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("client_workspaces.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[str] = mapped_column(String(36), ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    invoice_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("structured_invoices.id", ondelete="CASCADE"), index=True
    )

    line_index: Mapped[int] = mapped_column(Integer, nullable=False)
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    sku: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    hsn: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    uom: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    quantity: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    unit_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    tax_rate: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    amount: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    bbox_json: Mapped[Optional[List[float]]] = mapped_column(JSON, nullable=True)
    source_text: Mapped[str] = mapped_column(Text, default="", nullable=False)

    invoice: Mapped["StructuredInvoice"] = relationship(back_populates="line_items")


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index", name="uq_doc_chunk_idx"),
        Index("ix_chunk_scope", "firm_id", "client_workspace_id", "document_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    firm_id: Mapped[str] = mapped_column(String(36), ForeignKey("firms.id", ondelete="CASCADE"), index=True)
    client_workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("client_workspaces.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[str] = mapped_column(String(36), ForeignKey("documents.id", ondelete="CASCADE"), index=True)

    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    section_title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    chunk_type: Mapped[str] = mapped_column(String(32), default="text", nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    context_prefix: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    bbox_json: Mapped[Optional[List[float]]] = mapped_column(JSON, nullable=True)
    embedding_json: Mapped[Optional[List[float]]] = mapped_column(JSON, nullable=True)
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    document: Mapped["Document"] = relationship(back_populates="chunks")


class ChatSession(Base):
    __tablename__ = "chat_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    firm_id: Mapped[str] = mapped_column(String(36), ForeignKey("firms.id", ondelete="CASCADE"), index=True)
    client_workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("client_workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(255), default="Workspace Research", nullable=False)
    document_scope_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    messages: Mapped[List["ChatMessage"]] = relationship(
        back_populates="session", cascade="all, delete-orphan", order_by="ChatMessage.created_at"
    )


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    session_id: Mapped[str] = mapped_column(String(36), ForeignKey("chat_sessions.id", ondelete="CASCADE"), index=True)
    firm_id: Mapped[str] = mapped_column(String(36), ForeignKey("firms.id", ondelete="CASCADE"), index=True)
    client_workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("client_workspaces.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # user | assistant
    content: Mapped[str] = mapped_column(Text, nullable=False)
    cache_status: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)  # HIT | MISS | BYPASS
    cache_key: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    latency_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    no_answer: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    session: Mapped["ChatSession"] = relationship(back_populates="messages")
    citations: Mapped[List["Citation"]] = relationship(back_populates="message", cascade="all, delete-orphan")


class Citation(Base):
    __tablename__ = "citations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    message_id: Mapped[str] = mapped_column(String(36), ForeignKey("chat_messages.id", ondelete="CASCADE"), index=True)
    firm_id: Mapped[str] = mapped_column(String(36), ForeignKey("firms.id", ondelete="CASCADE"), index=True)
    client_workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("client_workspaces.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[str] = mapped_column(String(36), ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    document_name: Mapped[str] = mapped_column(String(255), nullable=False)
    chunk_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    section_title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    snippet: Mapped[str] = mapped_column(Text, nullable=False)
    surrounding_context: Mapped[str] = mapped_column(Text, default="", nullable=False)
    bbox_json: Mapped[Optional[List[float]]] = mapped_column(JSON, nullable=True)
    score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    role_tag: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    message: Mapped["ChatMessage"] = relationship(back_populates="citations")


class QueryCache(Base):
    __tablename__ = "query_cache"
    __table_args__ = (Index("ix_qcache_scope_exp", "firm_id", "client_workspace_id", "expires_at"),)

    cache_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    firm_id: Mapped[str] = mapped_column(String(36), ForeignKey("firms.id", ondelete="CASCADE"), index=True)
    client_workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("client_workspaces.id", ondelete="CASCADE"), index=True
    )
    index_version: Mapped[int] = mapped_column(Integer, nullable=False)
    normalized_query: Mapped[str] = mapped_column(Text, nullable=False)
    document_scope: Mapped[str] = mapped_column(String(64), nullable=False)
    config_version: Mapped[str] = mapped_column(String(64), nullable=False)
    response_json: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False)
    hit_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
