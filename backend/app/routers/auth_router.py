"""Authentication routes: self-serve isolated firm signup, login, and user profile."""

import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import create_access_token, get_current_user, hash_password, verify_password
from app.database import get_db
from app.models import Firm, FirmMembership, User
from app.schemas import AuthResponse, FirmMembershipSummary, LoginRequest, SignupRequest, UserSummary

router = APIRouter(prefix="/auth", tags=["auth"])


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "practice"
    return f"{base[:40]}-{uuid.uuid4().hex[:6]}"


def _build_auth_response(db: Session, user: User) -> AuthResponse:
    rows = (
        db.query(FirmMembership, Firm)
        .join(Firm, FirmMembership.firm_id == Firm.id)
        .filter(FirmMembership.user_id == user.id)
        .order_by(Firm.name.asc())
        .all()
    )
    firms = [
        FirmMembershipSummary(
            firm_id=f.id,
            firm_name=f.name,
            firm_slug=f.slug,
            role=m.role,
        )
        for m, f in rows
    ]
    token = create_access_token(user.id, user.email)
    return AuthResponse(
        access_token=token,
        user=UserSummary(id=user.id, email=user.email, full_name=user.full_name),
        firms=firms,
    )


@router.post("/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def signup(req: SignupRequest, db: Session = Depends(get_db)) -> AuthResponse:
    """Register a new user and create a brand-new isolated accounting firm (never joins existing firms)."""
    email_norm = req.email.strip().lower()
    if db.query(User).filter(User.email == email_norm).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists")

    user = User(
        email=email_norm,
        full_name=req.full_name.strip(),
        password_hash=hash_password(req.password),
    )
    db.add(user)
    db.flush()

    firm = Firm(
        name=req.firm_name.strip(),
        slug=_slugify(req.firm_name),
        created_by_user_id=user.id,
    )
    db.add(firm)
    db.flush()

    db.add(FirmMembership(firm_id=firm.id, user_id=user.id, role="owner"))
    db.commit()
    db.refresh(user)
    return _build_auth_response(db, user)


@router.post("/login", response_model=AuthResponse)
def login(req: LoginRequest, db: Session = Depends(get_db)) -> AuthResponse:
    """Authenticate an existing user and return a JWT plus firm memberships."""
    email_norm = req.email.strip().lower()
    user = db.query(User).filter(User.email == email_norm, User.is_active.is_(True)).first()
    if not user or not verify_password(req.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    return _build_auth_response(db, user)


@router.get("/me", response_model=AuthResponse)
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> AuthResponse:
    """Return current user profile and firm memberships."""
    return _build_auth_response(db, user)
