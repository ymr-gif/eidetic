import logging
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

import config
from config import JWT_EXPIRE_MINUTES
from core.db import get_db
from auth import login_guard
from auth.schemas import Token, RegisterRequest
from auth.security import account_claims, authenticate_user, create_access_token, get_current_user, hash_password, hash_api_key
from auth.signup_rules import check_new_password, clean_username
from models import Invitation, User
from services.demo import count_live_demo_accounts, mint_ephemeral_demo, pool_spend_usd

logger      = logging.getLogger("auth")
auth_router = APIRouter(prefix="/auth", tags=["auth"])


@auth_router.post("/token", response_model=Token)
async def login(
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: AsyncSession = Depends(get_db),
    request: Request = None,
):
    async with login_guard.attempt(request, form_data.username) as was_right:
        user = await authenticate_user(form_data.username, form_data.password, db)
        if user:
            await was_right()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if config.DEMO_EPHEMERAL_ENABLED and user.username == config.DEMO_SEED_USERNAME:
        if await pool_spend_usd(db) >= config.DEMO_GLOBAL_CAP_USD:
            raise HTTPException(
                status_code=503,
                detail="Demo is at capacity right now — please try again later.",
            )
        if config.DEMO_MAX_LIVE_ACCOUNTS > 0 and await count_live_demo_accounts(db) >= config.DEMO_MAX_LIVE_ACCOUNTS:
            raise HTTPException(
                status_code=503,
                detail="Demo is at capacity right now — please try again later.",
            )
        user = await mint_ephemeral_demo(db)
        logger.info("[auth] demo mint username=%s", user.username)
    else:
        logger.info("[auth] login success username=%s", user.username)

    expires = timedelta(minutes=JWT_EXPIRE_MINUTES)
    token   = create_access_token(account_claims(user), expires_delta=expires)
    return Token(access_token=token, token_type="bearer", expires_in=int(expires.total_seconds()))


@auth_router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(payload: RegisterRequest, db: AsyncSession = Depends(get_db)):
    username = clean_username(payload.username)
    check_new_password(payload.password, username)

    # Same name in other capitals counts as taken: "Admin" next to "admin".
    taken = await db.execute(
        select(User.id).where(func.lower(User.username) == username.lower()).limit(1)
    )
    if taken.scalar_one_or_none() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username already taken")

    # Invite gate — read at call time so /admin/env live-reload takes effect
    # (do NOT revert to `from config import REQUIRE_INVITE`; that freezes it at import).
    invite: Invitation | None = None
    if config.REQUIRE_INVITE:
        token = getattr(payload, "invite_token", None)
        if not token:
            raise HTTPException(status_code=403, detail="Invite token required")
        result = await db.execute(
            select(Invitation).where(Invitation.token == token).with_for_update()
        )
        invite = result.scalar_one_or_none()
        if not invite:
            raise HTTPException(status_code=403, detail="Invalid invite token")
        if invite.used_by_id is not None:
            raise HTTPException(status_code=403, detail="Invite token already used")
        if invite.expires_at and invite.expires_at < datetime.now(timezone.utc):
            raise HTTPException(status_code=403, detail="Invite token expired")

    user = User(username=username, hashed_password=hash_password(payload.password),
                role="user", is_active=True)
    try:
        db.add(user)
        await db.flush()

        # Mark invite as used
        if invite:
            invite.used_by_id = user.id
            invite.used_at    = datetime.now(timezone.utc)

        await db.commit()
        await db.refresh(user)
    except Exception:
        await db.rollback()
        logger.exception("[auth] register failed")
        raise HTTPException(status_code=500, detail="Registration failed")

    logger.info("[auth] registered username=%s", user.username)
    return {"username": user.username, "role": user.role}


@auth_router.get("/me")
async def me(current_user: User = Depends(get_current_user)):
    return {
        "username": current_user.username,
        "email": current_user.email,
        "role": current_user.role,
        "has_api_key": current_user.api_key is not None,
        "has_onboarded": current_user.has_onboarded,
    }


@auth_router.post("/me/api-key", status_code=201)
async def generate_api_key(
    current_user: User         = Depends(get_current_user),
    db:           AsyncSession = Depends(get_db),
):
    key = secrets.token_urlsafe(48)
    current_user.api_key = hash_api_key(key)
    await db.commit()
    return {"api_key": key}


@auth_router.post("/me/onboarding-complete")
async def onboarding_complete(
    current_user: User         = Depends(get_current_user),
    db:           AsyncSession = Depends(get_db),
):
    current_user.has_onboarded = True
    await db.commit()
    return {"has_onboarded": True}


@auth_router.patch("/me/email")
async def set_email(
    body: dict,
    current_user: User         = Depends(get_current_user),
    db:           AsyncSession = Depends(get_db),
):
    email = body.get("email")
    if email is not None:
        if not isinstance(email, str) or not email.strip():
            raise HTTPException(status_code=422, detail="Invalid email")
        email = email.strip()
        result = await db.execute(
            select(User).where(User.email == email, User.id != current_user.id)
        )
        if result.scalar_one_or_none():
            raise HTTPException(status_code=409, detail="Email already taken")
    current_user.email = email
    await db.commit()
    return {"email": email}


@auth_router.delete("/me/api-key")
async def revoke_api_key(
    current_user: User         = Depends(get_current_user),
    db:           AsyncSession = Depends(get_db),
):
    current_user.api_key = None
    await db.commit()
    return {"ok": True}
