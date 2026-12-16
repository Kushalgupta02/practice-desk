"""Authentication, password hashing, JWT tokens, and strict server-side multi-tenant RBAC guards."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import (
    Citation,
    ClientAssignment,
    ClientWorkspace,
    Document,
    Firm,
    FirmMembership,
    User,
)

_ph = PasswordHasher()
_bearer = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _ph.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2 hash."""
    try:
        return _ph.verify(password_hash, password)
    except VerifyMismatchError:
        return False
    except Exception:
        return False


def create_access_token(user_id: str, email: str) -> str:
    """Mint a signed JWT containing user identity (never trusting client-supplied firm/workspace claims)."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "email": email,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.jwt_access_token_expire_minutes)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict:
    settings = get_settings()
    try:
        return jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token",
        ) from exc


def get_current_user(
    creds: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
    access_token: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
) -> User:
    """Resolve authenticated user from Authorization Bearer header (or signed download token)."""
    raw_token = creds.credentials if creds else access_token
    if not raw_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")

    claims = decode_access_token(raw_token)
    user_id = claims.get("sub")
    if not user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authentication payload")

    user = db.query(User).filter(User.id == user_id, User.is_active.is_(True)).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive")
    return user


@dataclass
class WorkspaceAuthContext:
    user: User
    firm: Firm
    membership: FirmMembership
    workspace: ClientWorkspace
    assignment: Optional[ClientAssignment]


def require_firm_membership(
    db: Session,
    user: User,
    firm_id: str,
    allowed_roles: Optional[set[str]] = None,
) -> tuple[Firm, FirmMembership]:
    """Enforce that user belongs to firm_id with an optional allowed role."""
    firm = db.query(Firm).filter(Firm.id == firm_id).first()
    membership = (
        db.query(FirmMembership)
        .filter(FirmMembership.firm_id == firm_id, FirmMembership.user_id == user.id)
        .first()
    )
    if not firm or not membership:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied to firm resource")
    if allowed_roles and membership.role not in allowed_roles:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient firm permissions")
    return firm, membership


def require_workspace_access(
    db: Session,
    user: User,
    workspace_id: str,
    require_write: bool = False,
) -> WorkspaceAuthContext:
    """Enforce BOTH firm boundary and client-workspace assignment on the server."""
    workspace = db.query(ClientWorkspace).filter(ClientWorkspace.id == workspace_id).first()
    if not workspace:
        # Uniform error to avoid leaking tenant resource existence
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or access denied")

    firm = db.query(Firm).filter(Firm.id == workspace.firm_id).first()
    membership = (
        db.query(FirmMembership)
        .filter(FirmMembership.firm_id == workspace.firm_id, FirmMembership.user_id == user.id)
        .first()
    )
    if not firm or not membership:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied across firm boundary")

    assignment = (
        db.query(ClientAssignment)
        .filter(
            ClientAssignment.client_workspace_id == workspace.id,
            ClientAssignment.firm_id == workspace.firm_id,
            ClientAssignment.user_id == user.id,
        )
        .first()
    )

    if membership.role in ("owner", "admin"):
        return WorkspaceAuthContext(
            user=user, firm=firm, membership=membership, workspace=workspace, assignment=assignment
        )

    if not assignment:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: user is not assigned to this client workspace",
        )

    # Both assigned accountants and permitted client users can upload and chat inside their assigned workspace.
    return WorkspaceAuthContext(
        user=user, firm=firm, membership=membership, workspace=workspace, assignment=assignment
    )


def require_document_access(
    db: Session,
    user: User,
    document_id: str,
    require_write: bool = False,
) -> tuple[Document, WorkspaceAuthContext]:
    """Enforce both firm and workspace access for any document-level route."""
    doc = db.query(Document).filter(Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found or access denied")
    ctx = require_workspace_access(db, user, doc.client_workspace_id, require_write=require_write)
    if doc.firm_id != ctx.firm.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cross-firm access denied")
    return doc, ctx


def require_citation_access(
    db: Session,
    user: User,
    citation_id: str,
) -> tuple[Citation, WorkspaceAuthContext]:
    """Enforce both firm and workspace access for citation lookup/navigation."""
    cit = db.query(Citation).filter(Citation.id == citation_id).first()
    if not cit:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Citation not found or access denied")
    ctx = require_workspace_access(db, user, cit.client_workspace_id)
    if cit.firm_id != ctx.firm.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cross-firm citation access denied")
    return cit, ctx
