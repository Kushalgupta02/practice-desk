"""Firm management and member invitation routes with server-side RBAC."""

import re
from typing import List
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import get_current_user, hash_password, require_firm_membership
from app.database import get_db
from app.models import ClientAssignment, Firm, FirmMembership, User
from app.schemas import FirmCreateRequest, FirmMembershipSummary, InviteMemberRequest, MemberOut

router = APIRouter(prefix="/firms", tags=["firms"])


@router.get("", response_model=List[FirmMembershipSummary])
def list_my_firms(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> List[FirmMembershipSummary]:
    """List only firms where the authenticated user holds an active membership."""
    rows = (
        db.query(FirmMembership, Firm)
        .join(Firm, FirmMembership.firm_id == Firm.id)
        .filter(FirmMembership.user_id == user.id)
        .order_by(Firm.name.asc())
        .all()
    )
    return [
        FirmMembershipSummary(firm_id=f.id, firm_name=f.name, firm_slug=f.slug, role=m.role)
        for m, f in rows
    ]


@router.post("", response_model=FirmMembershipSummary, status_code=status.HTTP_201_CREATED)
def create_firm(
    req: FirmCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FirmMembershipSummary:
    """Create a new isolated firm owned by the current user."""
    base = re.sub(r"[^a-z0-9]+", "-", req.name.lower()).strip("-") or "firm"
    firm = Firm(name=req.name.strip(), slug=f"{base[:40]}-{uuid.uuid4().hex[:6]}", created_by_user_id=user.id)
    db.add(firm)
    db.flush()
    membership = FirmMembership(firm_id=firm.id, user_id=user.id, role="owner")
    db.add(membership)
    db.commit()
    return FirmMembershipSummary(firm_id=firm.id, firm_name=firm.name, firm_slug=firm.slug, role=membership.role)


@router.get("/{firm_id}/members", response_model=List[MemberOut])
def list_firm_members(
    firm_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> List[MemberOut]:
    """List members of a firm (restricted to members of that firm)."""
    require_firm_membership(db, user, firm_id)
    rows = (
        db.query(FirmMembership, User)
        .join(User, FirmMembership.user_id == User.id)
        .filter(FirmMembership.firm_id == firm_id)
        .order_by(User.full_name.asc())
        .all()
    )
    assigns = db.query(ClientAssignment).filter(ClientAssignment.firm_id == firm_id).all()
    ws_by_user = {}
    for a in assigns:
        ws_by_user.setdefault(a.user_id, []).append(a.client_workspace_id)
    return [
        MemberOut(
            user_id=u.id,
            email=u.email,
            full_name=u.full_name,
            role=m.role,
            assigned_workspace_ids=ws_by_user.get(u.id, []),
        )
        for m, u in rows
    ]


@router.post("/{firm_id}/members", response_model=MemberOut, status_code=status.HTTP_201_CREATED)
def invite_or_add_member(
    firm_id: str,
    req: InviteMemberRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MemberOut:
    """Create/add a member to firm_id (owner/admin only)."""
    require_firm_membership(db, user, firm_id, allowed_roles={"owner", "admin"})
    email_norm = req.email.strip().lower()
    target = db.query(User).filter(User.email == email_norm).first()
    if not target:
        target = User(
            email=email_norm,
            full_name=req.full_name.strip(),
            password_hash=hash_password(req.password),
        )
        db.add(target)
        db.flush()

    existing = (
        db.query(FirmMembership)
        .filter(FirmMembership.firm_id == firm_id, FirmMembership.user_id == target.id)
        .first()
    )
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="User is already a member of this firm")

    membership = FirmMembership(firm_id=firm_id, user_id=target.id, role=req.role)
    db.add(membership)
    db.commit()
    return MemberOut(
        user_id=target.id,
        email=target.email,
        full_name=target.full_name,
        role=membership.role,
        assigned_workspace_ids=[],
    )
