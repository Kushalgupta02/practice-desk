"use client";

export function getApiBase(): string {
  if (typeof document !== "undefined") {
    const meta = document.querySelector('meta[name="pd-api-base"]')?.getAttribute("content");
    if (meta) return meta.replace(/\/$/, "");
  }
  return (process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000").replace(/\/$/, "");
}

export const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000";

export interface UserSummary {
  id: string;
  email: string;
  full_name: string;
}

export interface FirmMembership {
  firm_id: string;
  firm_name: string;
  firm_slug: string;
  role: string;
}

export interface AuthResponse {
  access_token: string;
  token_type: string;
  user: UserSummary;
  firms: FirmMembership[];
}

export interface ClientWorkspace {
  id: string;
  firm_id: string;
  name: string;
  code: string;
  description?: string | null;
  index_version: number;
  document_count: number;
  ready_count: number;
  processing_count: number;
  failed_count: number;
  created_at: string;
}

export interface DocumentJob {
  id: string;
  document_id: string;
  status: string;
  stage: string;
  attempt_count: number;
  max_retries: number;
  last_error?: string | null;
  extraction_ms?: number | null;
  ocr_ms?: number | null;
  indexing_ms?: number | null;
  created_at: string;
  started_at?: string | null;
  finished_at?: string | null;
}

export interface DocumentRecord {
  id: string;
  firm_id: string;
  client_workspace_id: string;
  original_filename: string;
  mime_type: string;
  file_extension: string;
  size_bytes: number;
  sha256: string;
  document_type: string;
  page_count?: number | null;
  status: string;
  stage: string;
  error_message?: string | null;
  error_stage?: string | null;
  duplicate_count: number;
  created_at: string;
  updated_at: string;
  ready_at?: string | null;
  latest_job?: DocumentJob | null;
}

export interface UploadItemResult {
  document_id: string;
  job_id?: string | null;
  original_filename: string;
  sha256: string;
  status: string;
  stage: string;
  duplicate: boolean;
  message: string;
}

export interface BatchUploadResponse {
  firm_id: string;
  client_workspace_id: string;
  accepted: UploadItemResult[];
}

export interface TextBlock {
  block_id: string;
  text: string;
  bbox: number[];
  confidence?: number | null;
  is_handwritten: boolean;
  needs_review: boolean;
  source: string;
}

export interface ExtractedTable {
  table_index: number;
  headers: string[];
  rows: string[][];
  bbox?: number[] | null;
  confidence?: number | null;
}

export interface DocumentPageData {
  page_number: number;
  extraction_method: string;
  applied_rotation_deg: number;
  deskew_angle_deg: number;
  avg_confidence?: number | null;
  page_width: number;
  page_height: number;
  image_url?: string | null;
  transcription_text: string;
  blocks: TextBlock[];
  tables: ExtractedTable[];
}

export interface ExtractedFieldItem {
  id: string;
  page_number: number;
  category: string;
  field_name: string;
  field_value?: string | null;
  severity: string;
  confidence?: number | null;
  extraction_method: string;
  bbox?: number[] | null;
  source_text: string;
  metadata: Record<string, unknown>;
}

export interface InvoiceLineItem {
  line_index: number;
  page_number: number;
  sku?: string | null;
  description: string;
  hsn?: string | null;
  uom?: string | null;
  quantity?: number | null;
  unit_price?: number | null;
  tax_rate?: number | null;
  amount?: number | null;
  confidence?: number | null;
  bbox?: number[] | null;
  source_text: string;
}

export interface StructuredInvoice {
  doc_kind: string;
  vendor_name?: string | null;
  vendor_gstin?: string | null;
  buyer_name?: string | null;
  buyer_gstin?: string | null;
  manufacturer_name?: string | null;
  manufacturer_gstin?: string | null;
  invoice_number?: string | null;
  original_invoice_ref?: string | null;
  invoice_date?: string | null;
  currency?: string | null;
  subtotal_amount?: number | null;
  tax_amount?: number | null;
  total_amount?: number | null;
  computed_line_sum?: number | null;
  has_total_mismatch: boolean;
  mismatch_details?: string | null;
  provenance: Record<string, Record<string, unknown>>;
  line_items: InvoiceLineItem[];
}

export interface DocumentExtraction {
  document: DocumentRecord;
  pages: DocumentPageData[];
  extracted_fields: ExtractedFieldItem[];
  warnings: ExtractedFieldItem[];
  structured_invoice?: StructuredInvoice | null;
}

export interface CitationItem {
  id: string;
  document_id: string;
  document_name: string;
  chunk_id?: string | null;
  page_number: number;
  section_title?: string | null;
  snippet: string;
  surrounding_context: string;
  bbox?: number[] | null;
  score: number;
  role_tag?: string | null;
}

export interface ChatMessageItem {
  id: string;
  role: string;
  content: string;
  cache_status?: string | null;
  cache_key?: string | null;
  latency_ms?: number | null;
  no_answer: boolean;
  citations: CitationItem[];
  created_at: string;
}

export interface ChatResponse {
  session_id: string;
  firm_id: string;
  client_workspace_id: string;
  index_version: number;
  answer: string;
  no_answer: boolean;
  cache_status: string;
  cache_key: string;
  latency_ms: number;
  citations: CitationItem[];
  messages: ChatMessageItem[];
}

export interface SearchHit {
  chunk_id: string;
  document_id: string;
  document_name: string;
  page_number: number;
  section_title?: string | null;
  chunk_type: string;
  snippet: string;
  surrounding_context: string;
  bbox?: number[] | null;
  score: number;
  lexical_score: number;
  semantic_score: number;
}

export interface SearchResponse {
  firm_id: string;
  client_workspace_id: string;
  index_version: number;
  query: string;
  normalized_query: string;
  cache_status: string;
  cache_key: string;
  latency_ms: number;
  results: SearchHit[];
}

export interface FirmMember {
  user_id: string;
  email: string;
  full_name: string;
  role: string;
  assigned_workspace_ids: string[];
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export async function apiFetch<T>(
  path: string,
  token: string | null,
  options: RequestInit = {}
): Promise<T> {
  const headers = new Headers(options.headers || {});
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  if (!(options.body instanceof FormData) && !headers.has("Content-Type") && options.body) {
    headers.set("Content-Type", "application/json");
  }

  const res = await fetch(`${getApiBase()}${path}`, {
    ...options,
    headers,
  });
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (data?.detail) msg = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch {
      // ignore json parse failure
    }
    throw new ApiError(res.status, msg);
  }
  return res.json() as Promise<T>;
}

export async function fetchAuthorizedBlobUrl(path: string, token: string): Promise<string> {
  const res = await fetch(`${getApiBase()}${path}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) {
    throw new ApiError(res.status, `Unable to fetch protected resource (${res.status})`);
  }
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}
