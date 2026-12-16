# Access Control Implementation (`backend/app/auth.py`)

## Authorization Enforcement Flow

Every protected API request executes server-side checks using the database — never trusting client-supplied `firm_id` headers or frontend route parameters:

1. **Token Verification (`get_current_user`)**:
   - Extracts JWT from `Authorization: Bearer <token>`.
   - Validates signature (`HS256`) and expiration, then resolves active `User` from `users`.
2. **Workspace Access (`require_workspace_access`)**:
   - Resolves `ClientWorkspace` by `workspace_id` (`404` if missing).
   - Queries `FirmMembership` for `(workspace.firm_id, user.id)`.
   - If no membership exists -> **immediately raises `403 Forbidden`** (blocks cross-firm access).
   - If `membership.role in ("owner", "admin")` -> grants access within that firm only.
   - If `membership.role in ("accountant", "client_user")` -> requires an explicit row in `client_assignments` matching `(workspace.id, workspace.firm_id, user.id)` -> otherwise **raises `403 Forbidden`** (blocks unassigned same-firm access).
3. **Document & Citation Access (`require_document_access`, `require_citation_access`)**:
   - Fetches `Document` or `Citation`, calls `require_workspace_access(db, user, resource.client_workspace_id)`, and asserts `resource.firm_id == ctx.firm.id`.
4. **Chat Session & Search Scope**:
   - `ChatSession` lookup verifies `session.firm_id == ctx.firm.id`, `session.client_workspace_id == ctx.workspace.id`, AND `session.user_id == user.id`. Passing a session ID from Juniper while querying Meridian fails with `403 Forbidden`.
   - `document_id` filters on `/search` and `/chat` are validated against `(firm_id, client_workspace_id)` before querying.
