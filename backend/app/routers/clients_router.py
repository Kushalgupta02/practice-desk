"""Client workspace creation, listing, and accountant/client assignment routes."""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_firm_membership, require_workspace_access
from app.database import get_db
from app.models import ClientAssignment, ClientWorkspace, Document, FirmMembership
from app.schemas import ClientAssignmentRequest, ClientWorkspaceCreateRequest, ClientWorkspaceOut

router = APIRouter(tags=["clients"])


def _serialize_workspace(db: Session, ws: ClientWorkspace) -> ClientWorkspaceOut:
    counts = dict(
        db.query(Document.status, func.count(Document.id))
        .filter(Document.client_workspace_id == ws.id)
        .group_by(Document.status)
        .all()
    )
    total = sum(counts.values())
    return ClientWorkspaceOut(
        id=ws.id,
        firm_id=ws.firm_id,
        name=ws.name,
        code=ws.code,
        description=ws.description,
        index_version=ws.index_version,
        document_count=total,
        ready_count=counts.get("READY", 0),
        processing_count=counts.get("QUEUED", 0) + counts.get("PROCESSING", 0),
        failed_count=counts.get("FAILED", 0),
        created_at=ws.created_at,
    )


@router.get("/clients", response_model=List[ClientWorkspaceOut])
def list_accessible_clients(
    firm_id: Optional[str] = Query(default=None),
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> List[ClientWorkspaceOut]:
    """
    List client workspaces accessible to the authenticated user:
    - Owners/admins see all workspaces in their firm(s).
    - Accountants and client users see ONLY explicitly assigned workspaces.
    """
    memberships = db.query(FirmMembership).filter(FirmMembership.user_id == user.id).all()
    if firm_id:
        memberships = [m for m in memberships if m.firm_id == firm_id]
        if not memberships:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied to firm")

    admin_firm_ids = [m.firm_id for m in memberships if m.role in ("owner", "admin")]
    restricted_firm_ids = [m.firm_id for m in memberships if m.role not in ("owner", "admin")]

    workspaces: List[ClientWorkspace] = []
    if admin_firm_ids:
        workspaces.extend(
            db.query(ClientWorkspace)
            .filter(ClientWorkspace.firm_id.in_(admin_firm_ids))
            .order_by(ClientWorkspace.name.asc())
            .all()
        )
    if restricted_firm_ids:
        assigned_ws = (
            db.query(ClientWorkspace)
            .join(ClientAssignment, ClientAssignment.client_workspace_id == ClientWorkspace.id)
            .filter(
                ClientWorkspace.firm_id.in_(restricted_firm_ids),
                ClientAssignment.user_id == user.id,
            )
            .order_by(ClientWorkspace.name.asc())
            .all()
        )
        workspaces.extend(assigned_ws)

    # Deduplicate preserving order
    seen = set()
    unique_ws = []
    for ws in workspaces:
        if ws.id not in seen:
            seen.add(ws.id)
            unique_ws.append(ws)
    return [_serialize_workspace(db, ws) for ws in unique_ws]


@router.post("/firms/{firm_id}/clients", response_model=ClientWorkspaceOut, status_code=status.HTTP_201_CREATED)
def create_client_workspace(
    firm_id: str,
    req: ClientWorkspaceCreateRequest,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ClientWorkspaceOut:
    """Create a client workspace inside firm_id (owner/admin only)."""
    require_firm_membership(db, user, firm_id, allowed_roles={"owner", "admin"})
    dup = (
        db.query(ClientWorkspace)
        .filter(ClientWorkspace.firm_id == firm_id, ClientWorkspace.name == req.name.strip())
        .first()
    )
    if dup:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Client workspace with this name already exists")

    ws = ClientWorkspace(
        firm_id=firm_id,
        name=req.name.strip(),
        code=req.code.strip().upper(),
        description=req.description.strip() if req.description else None,
    )
    db.add(ws)
    db.commit()
    db.refresh(ws)
    return _serialize_workspace(db, ws)


@router.get("/clients/{workspace_id}", response_model=ClientWorkspaceOut)
def get_client_workspace(
    workspace_id: str,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ClientWorkspaceOut:
    """Fetch client workspace details after verifying both firm and client boundaries."""
    ctx = require_workspace_access(db, user, workspace_id)
    return _serialize_workspace(db, ctx.workspace)


@router.post("/clients/{workspace_id}/assignments", status_code=status.HTTP_201_CREATED)
def assign_user_to_client(
    workspace_id: str,
    req: ClientAssignmentRequest,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Assign an existing member of the same firm to a client workspace (owner/admin only)."""
    ctx = require_workspace_access(db, user, workspace_id)
    if ctx.membership.role not in ("owner", "admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only firm owners/admins can assign members")

    target_membership = (
        db.query(FirmMembership)
        .filter(FirmMembership.firm_id == ctx.firm.id, FirmMembership.user_id == req.user_id)
        .first()
    )
    if not target_membership:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Target user must belong to the same firm before workspace assignment",
        )

    existing = (
        db.query(ClientAssignment)
        .filter(ClientAssignment.client_workspace_id == workspace_id, ClientAssignment.user_id == req.user_id)
        .first()
    )
    if existing:
        existing.assignment_role = req.assignment_role
        db.commit()
        return {"status": "updated", "client_workspace_id": workspace_id, "user_id": req.user_id}

    db.add(
        ClientAssignment(
            firm_id=ctx.firm.id,
            client_workspace_id=workspace_id,
            user_id=req.user_id,
            assignment_role=req.assignment_role,
        )
    )
    db.commit()
    return {"status": "assigned", "client_workspace_id": workspace_id, "user_id": req.user_id}
