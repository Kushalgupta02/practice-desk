# API Contracts

All authenticated endpoints require `Authorization: Bearer <jwt>`. Errors return JSON `{"detail": "..."}`.

## 1. Authentication (`/auth`)

| Method & Path | Auth | Request Body | Response (`200`/`201`) | Errors |
|---|---|---|---|---|
| `POST /auth/signup` | Public | `{email, full_name, password, firm_name}` | `201`: `{access_token, user, firms[]}` (creates new isolated firm) | `409` duplicate email, `422` validation |
| `POST /auth/login` | Public | `{email, password}` | `200`: `{access_token, user, firms[]}` | `401` invalid credentials |
| `GET /auth/me` | Bearer | — | `200`: `{access_token, user, firms[]}` | `401` unauthenticated |

## 2. Firms & Members (`/firms`)

| Method & Path | Auth / Role | Request Body | Response | Errors |
|---|---|---|---|---|
| `GET /firms` | Member | — | `200`: `[FirmMembershipSummary]` | `401` |
| `POST /firms` | Authenticated | `{name}` | `201`: `FirmMembershipSummary` (`owner`) | `401`, `422` |
| `GET /firms/{firm_id}/members` | Same-firm member | — | `200`: `[MemberOut]` | `403` cross-firm |
| `POST /firms/{firm_id}/members` | `owner` or `admin` | `{email, full_name, password, role}` | `201`: `MemberOut` | `403`, `409` |

## 3. Client Workspaces (`/clients`)

| Method & Path | Auth / Role | Request / Query | Response | Errors |
|---|---|---|---|---|
| `GET /clients` | Member | `?firm_id=` optional | `200`: `[ClientWorkspaceOut]` (owners see all firm workspaces; accountants/client users see only assigned) | `403` |
| `POST /firms/{firm_id}/clients` | `owner` or `admin` | `{name, code, description?}` | `201`: `ClientWorkspaceOut` | `403`, `409` |
| `GET /clients/{workspace_id}` | Assigned or firm admin | — | `200`: `ClientWorkspaceOut` | `403`, `404` |
| `POST /clients/{workspace_id}/assignments` | `owner` or `admin` | `{user_id, assignment_role}` | `201`: `{status, client_workspace_id, user_id}` | `400`, `403` |

## 4. Documents & Extraction (`/clients/{id}/documents`, `/documents/{id}`)

| Method & Path | Auth | Request | Response | Errors |
|---|---|---|---|---|
| `GET /clients/{workspace_id}/documents` | Workspace access | — | `200`: `[DocumentOut]` | `403`, `404` |
| `POST /clients/{workspace_id}/documents` | Workspace write | Multipart `files[]` + optional `simulate_transient_failures` | `202`: `{firm_id, client_workspace_id, accepted: [UploadItemResult]}` | `400` empty/bad header/quota, `413` >25MB, `415` bad type, `403` |
| `GET /documents/{document_id}` | Workspace access | — | `200`: `DocumentOut` | `403`, `404` |
| `GET /documents/{document_id}/status` | Workspace access | — | `200`: `DocumentJobOut` (`status`, `stage`, `attempt_count`, `last_error`) | `403`, `404` |
| `POST /documents/{document_id}/retry` | Workspace write | `{simulate_transient_failures?: int}` | `202`: `DocumentJobOut` | `403`, `404` |
| `GET /documents/{document_id}/extraction` | Workspace access | — | `200`: `DocumentExtractionResponse` (`pages`, `extracted_fields`, `warnings`, `structured_invoice`) | `403`, `404` |
| `GET /documents/{document_id}/export` | Workspace access | — | `200`: JSON attachment | `403`, `404` |
| `GET /documents/{document_id}/content` | Workspace access | — | `200`: raw PDF/PNG/JPEG stream | `403`, `404` |
| `GET /documents/{document_id}/pages/{page_number}/image` | Workspace access | — | `200`: upright PNG image stream | `403`, `404` |

## 5. Search, Chat & Citations

| Method & Path | Auth | Request | Response | Errors |
|---|---|---|---|---|
| `POST /clients/{workspace_id}/search` | Workspace access | `{query, document_id?, top_k?, bypass_cache?}` | `200`: `{index_version, cache_status, cache_key, latency_ms, results[]}` | `403`, `404` |
| `GET /clients/{workspace_id}/chat/sessions` | Workspace access | — | `200`: `[ChatSessionOut]` scoped to `user_id + workspace_id` | `403` |
| `POST /clients/{workspace_id}/chat` | Workspace access | `{query, session_id?, document_id?, bypass_cache?}` | `200`: `{session_id, index_version, answer, no_answer, cache_status, cache_key, latency_ms, citations[], messages[]}` | `403`, `404` |
| `GET /citations/{citation_id}` | Workspace access | — | `200`: `CitationOut` | `403`, `404` |

## 6. Observability

- `GET /health` (Public): `{status, database, redis, queue}`
- `GET /observability/metrics` (Authenticated): `{queue, firm_jobs_by_status, firm_jobs_by_stage, runtime}`
