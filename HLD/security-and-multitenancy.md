# Security & Multi-Tenancy Architecture

## 1. Tenant Isolation Model

- **Firm (`Firm`)**: Top-level tenant representing an accounting practice. Self-serve signup always provisions a new isolated firm (`owner` role) and never exposes or joins existing firms.
- **Workspace (`ClientWorkspace`)**: Second-level boundary within a firm representing an individual client.
- **RBAC Roles**:
  - `owner` / `admin`: Full management of their own firm's workspaces, members, assignments, uploads, and search/chat.
  - `accountant`: Read/write access **only** to explicitly assigned `ClientWorkspace`s within their firm.
  - `client_user`: Upload and chat access **only** inside their explicitly assigned `ClientWorkspace`; denied workspace creation, member management, and other clients.

## 2. Server-Side Enforcement Checklist

Every protected route calls `require_firm_membership`, `require_workspace_access`, `require_document_access`, or `require_citation_access`:

- Client-supplied `firm_id`, `workspace_id`, `document_id`, `citation_id`, and `session_id` are **never trusted** without server-side DB verification of both `(firm_id, user_id)` and `(client_workspace_id, user_id)`.
- Cross-firm and unassigned same-firm requests return HTTP `403` / `404` with generic messages that leak zero metadata (no filenames, firm names, or counts).
- Direct browser URL manipulation (e.g., `/documents/{other_firm_doc_id}/content`, `/citations/{other_cit_id}`) is blocked identically at the API layer.

## 3. Input, Storage & Prompt-Injection Safety

- **Upload Validation**: Checks file extension (`.pdf`, `.png`, `.jpg`, `.jpeg`), MIME type, non-empty size, 25 MB limit, 50 PDF/workspace quota, and **magic bytes** (`%PDF-`, PNG header, JPEG SOI marker).
- **Safe Storage Keys**: Uploaded bytes are stored under UUID keys (`firms/{firm_id}/workspaces/{workspace_id}/raw/{document_id}.{ext}`); user filenames are strictly display metadata and never touch filesystem paths (`LocalStorageBackend` additionally enforces canonical `.resolve()` root containment).
- **Prompt Injection Defense**: Uploaded documents are treated strictly as untrusted data. In deterministic QA mode, answers are assembled exclusively from validated DB entities and verbatim retrieved text; in optional LLM mode, retrieved passages are delimited as untrusted evidence with post-verified citations.
- **Auth & Secret Hygiene**: Passwords use Argon2id (`argon2-cffi`); JWTs use HMAC-SHA256 (`JWT_SECRET_KEY` via env); structured JSON logs explicitly redact keys containing `password`, `token`, `secret`, or `api_key`.
