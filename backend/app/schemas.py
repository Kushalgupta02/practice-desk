"""Typed Pydantic request and response contracts for Practice Desk API."""

from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


# --- Auth & Users ---

class SignupRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)
    full_name: str = Field(..., min_length=2, max_length=255)
    password: str = Field(..., min_length=6, max_length=128)
    firm_name: str = Field(..., min_length=2, max_length=255)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=1, max_length=128)


class UserSummary(BaseModel):
    id: str
    email: str
    full_name: str


class FirmMembershipSummary(BaseModel):
    firm_id: str
    firm_name: str
    firm_slug: str
    role: str


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserSummary
    firms: List[FirmMembershipSummary]


# --- Firms & Members ---

class FirmCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=255)


class InviteMemberRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)
    full_name: str = Field(..., min_length=2, max_length=255)
    password: str = Field(default="DemoPass123!", min_length=6, max_length=128)
    role: str = Field(..., pattern="^(admin|accountant|client_user)$")


class MemberOut(BaseModel):
    user_id: str
    email: str
    full_name: str
    role: str
    assigned_workspace_ids: List[str]


# --- Client Workspaces ---

class ClientWorkspaceCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=255)
    code: str = Field(..., min_length=2, max_length=64)
    description: Optional[str] = None


class ClientAssignmentRequest(BaseModel):
    user_id: str
    assignment_role: str = Field(default="accountant", pattern="^(accountant|client_user|lead)$")


class ClientWorkspaceOut(BaseModel):
    id: str
    firm_id: str
    name: str
    code: str
    description: Optional[str] = None
    index_version: int
    document_count: int = 0
    ready_count: int = 0
    processing_count: int = 0
    failed_count: int = 0
    created_at: datetime


# --- Documents & Jobs ---

class DocumentJobOut(BaseModel):
    id: str
    document_id: str
    status: str
    stage: str
    attempt_count: int
    max_retries: int
    last_error: Optional[str] = None
    extraction_ms: Optional[float] = None
    ocr_ms: Optional[float] = None
    indexing_ms: Optional[float] = None
    created_at: datetime
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


class DocumentOut(BaseModel):
    id: str
    firm_id: str
    client_workspace_id: str
    original_filename: str
    mime_type: str
    file_extension: str
    size_bytes: int
    sha256: str
    document_type: str
    page_count: Optional[int] = None
    status: str
    stage: str
    error_message: Optional[str] = None
    error_stage: Optional[str] = None
    duplicate_count: int = 0
    created_at: datetime
    updated_at: datetime
    ready_at: Optional[datetime] = None
    latest_job: Optional[DocumentJobOut] = None


class UploadItemResult(BaseModel):
    document_id: str
    job_id: Optional[str] = None
    original_filename: str
    sha256: str
    status: str
    stage: str
    duplicate: bool = False
    message: str


class BatchUploadResponse(BaseModel):
    firm_id: str
    client_workspace_id: str
    accepted: List[UploadItemResult]


class RetryRequest(BaseModel):
    simulate_transient_failures: int = Field(default=0, ge=0, le=5)


# --- Extraction & Provenance ---

class TextBlockOut(BaseModel):
    block_id: str
    text: str
    bbox: List[float]
    confidence: Optional[float] = None
    is_handwritten: bool = False
    needs_review: bool = False
    source: str = "native_pdf"


class TableOut(BaseModel):
    table_index: int
    headers: List[str]
    rows: List[List[str]]
    totals: Optional[List[str]] = None
    bbox: Optional[List[float]] = None
    confidence: Optional[float] = None


class DocumentPageOut(BaseModel):
    page_number: int
    extraction_method: str
    applied_rotation_deg: int
    deskew_angle_deg: float
    avg_confidence: Optional[float] = None
    page_width: float
    page_height: float
    image_url: Optional[str] = None
    transcription_text: str
    blocks: List[TextBlockOut]
    tables: List[TableOut]


class ExtractedFieldOut(BaseModel):
    id: str
    page_number: int
    category: str
    field_name: str
    field_value: Optional[str] = None
    severity: str
    confidence: Optional[float] = None
    extraction_method: str
    bbox: Optional[List[float]] = None
    source_text: str
    metadata: Dict[str, Any] = Field(default_factory=dict)


class InvoiceLineItemOut(BaseModel):
    line_index: int
    page_number: int
    sku: Optional[str] = None
    description: str
    hsn: Optional[str] = None
    uom: Optional[str] = None
    quantity: Optional[float] = None
    unit_price: Optional[float] = None
    tax_rate: Optional[float] = None
    amount: Optional[float] = None
    confidence: Optional[float] = None
    bbox: Optional[List[float]] = None
    source_text: str


class StructuredInvoiceOut(BaseModel):
    doc_kind: str
    vendor_name: Optional[str] = None
    vendor_gstin: Optional[str] = None
    buyer_name: Optional[str] = None
    buyer_gstin: Optional[str] = None
    manufacturer_name: Optional[str] = None
    manufacturer_gstin: Optional[str] = None
    invoice_number: Optional[str] = None
    original_invoice_ref: Optional[str] = None
    invoice_date: Optional[str] = None
    currency: Optional[str] = None
    subtotal_amount: Optional[float] = None
    tax_amount: Optional[float] = None
    total_amount: Optional[float] = None
    computed_line_sum: Optional[float] = None
    has_total_mismatch: bool = False
    mismatch_details: Optional[str] = None
    provenance: Dict[str, Any] = Field(default_factory=dict)
    line_items: List[InvoiceLineItemOut] = Field(default_factory=list)


class DocumentExtractionResponse(BaseModel):
    document: DocumentOut
    pages: List[DocumentPageOut]
    extracted_fields: List[ExtractedFieldOut]
    warnings: List[ExtractedFieldOut]
    structured_invoice: Optional[StructuredInvoiceOut] = None


# --- Search & Chat ---

class SearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    document_id: Optional[str] = None
    top_k: int = Field(default=8, ge=1, le=20)
    bypass_cache: bool = False


class SearchHitOut(BaseModel):
    chunk_id: str
    document_id: str
    document_name: str
    page_number: int
    section_title: Optional[str] = None
    chunk_type: str
    snippet: str
    surrounding_context: str
    bbox: Optional[List[float]] = None
    score: float
    lexical_score: float
    semantic_score: float


class SearchResponse(BaseModel):
    firm_id: str
    client_workspace_id: str
    index_version: int
    query: str
    normalized_query: str
    cache_status: str  # HIT | MISS | BYPASS
    cache_key: str
    latency_ms: float
    results: List[SearchHitOut]


class ChatRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    session_id: Optional[str] = None
    document_id: Optional[str] = None
    bypass_cache: bool = False


class CitationOut(BaseModel):
    id: str
    document_id: str
    document_name: str
    chunk_id: Optional[str] = None
    page_number: int
    section_title: Optional[str] = None
    snippet: str
    surrounding_context: str
    bbox: Optional[List[float]] = None
    score: float
    role_tag: Optional[str] = None


class ChatMessageOut(BaseModel):
    id: str
    role: str
    content: str
    cache_status: Optional[str] = None
    cache_key: Optional[str] = None
    latency_ms: Optional[float] = None
    no_answer: bool = False
    citations: List[CitationOut] = Field(default_factory=list)
    created_at: datetime


class ChatResponse(BaseModel):
    session_id: str
    firm_id: str
    client_workspace_id: str
    index_version: int
    answer: str
    no_answer: bool
    cache_status: str
    cache_key: str
    latency_ms: float
    citations: List[CitationOut]
    messages: List[ChatMessageOut]


class ChatSessionOut(BaseModel):
    id: str
    title: str
    document_scope_id: Optional[str] = None
    created_at: datetime
    messages: List[ChatMessageOut] = Field(default_factory=list)
