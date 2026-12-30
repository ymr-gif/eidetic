import asyncio
import hashlib
import hmac
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta, timezone, datetime

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
import bcrypt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from config import JWT_ALGORITHM, JWT_EXPIRE_MINUTES, JWT_SECRET_KEY
from core.db import get_db
from models import User

logger        = logging.getLogger("auth")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/token", auto_error=False)


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(plain.encode(), bcrypt.gensalt()).decode()


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode(), hashed.encode())
    except Exception:
        return False


# bcrypt is slow on purpose (~0.3s of CPU): off the event loop, and two at a time so a burst
# of logins can't take every core.
_bcrypt_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="bcrypt")

# For unknown usernames, so that answer takes as long as a wrong password does.
_NO_USER_HASH = bcrypt.hashpw(b"no such user", bcrypt.gensalt()).decode()


# Checks running or waiting; past this a login is told to come back (50 is about 8s of work).
_BCRYPT_MAX_PENDING = 50
_bcrypt_pending = 0


async def verify_password_async(plain: str, hashed: str) -> bool:
    global _bcrypt_pending
    if _bcrypt_pending >= _BCRYPT_MAX_PENDING:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Too many sign-ins right now, please try again in a moment.",
            headers={"Retry-After": "10"},
        )
    _bcrypt_pending += 1
    try:
        return await asyncio.get_running_loop().run_in_executor(_bcrypt_pool, verify_password, plain, hashed)
    finally:
        _bcrypt_pending -= 1


async def get_user(username: str, db: AsyncSession) -> User | None:
    result = await db.execute(select(User).where(User.username == username))
    return result.scalar_one_or_none()


async def authenticate_user(username: str, password: str, db: AsyncSession) -> User | None:
    user = await get_user(username, db)
    # Free the database connection before the slow check, so waiting logins can't use up the
    # pool. `user` stays readable and the session reopens if used.
    await db.close()
    if not user:
        await verify_password_async(password, _NO_USER_HASH)
        logger.warning("[auth] user not found username=%s", username)
        return None
    if not await verify_password_async(password, user.hashed_password):
        logger.warning("[auth] invalid password username=%s", username)
        return None
    return user


def _password_mark(user: User) -> str:
    """Short keyed digest of the stored password hash. Changes with the password."""
    return hmac.new(JWT_SECRET_KEY.encode(), user.hashed_password.encode(), hashlib.sha256).hexdigest()[:16]


def account_claims(user: User) -> dict:
    """Token claims that tie a login to one account and its current password."""
    return {"sub": user.username, "role": user.role, "uid": user.id, "pv": _password_mark(user)}


def _token_matches(payload: dict, user: User) -> bool:
    """False when the name now belongs to another account, or the password has changed since."""
    if payload.get("uid") is not None and payload["uid"] != user.id:
        return False
    if payload.get("pv") is not None and not hmac.compare_digest(str(payload["pv"]), _password_mark(user)):
        return False
    return True


def create_access_token(data: dict, expires_delta: timedelta | None = None) -> str:
    to_encode = data.copy()
    expire    = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=JWT_EXPIRE_MINUTES))
    to_encode.update({"exp": expire, "type": "access"})
    return jwt.encode(to_encode, JWT_SECRET_KEY, algorithm=JWT_ALGORITHM)


async def get_current_user(
    request: Request,
    token:   str | None = Depends(oauth2_scheme),
    db:      AsyncSession = Depends(get_db),
) -> User:
    exc = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if not token:
        raise exc

    # Try JWT first
    try:
        payload    = jwt.decode(token, JWT_SECRET_KEY, algorithms=[JWT_ALGORITHM], options={"verify_aud": False})
        username   = payload.get("sub")
        token_type = payload.get("type")
        if username and token_type == "access":
            user = await get_user(username, db)
            if user and user.is_active and _token_matches(payload, user):
                request.state.current_user = user
                return user
            raise exc
    except JWTError:
        pass

    # Fall back to API key lookup (token is hashed before storage)
    result = await db.execute(select(User).where(User.api_key == hash_api_key(token), User.api_key.isnot(None)))
    user = result.scalar_one_or_none()
    if user and user.is_active:
        request.state.current_user = user
        return user

    logger.warning("[auth] invalid token/api-key")
    raise exc


def require_role(required_role: str):
    def checker(user: User = Depends(get_current_user)):
        if user.role != required_role:
            logger.warning("[auth] forbidden role=%s required=%s", user.role, required_role)
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not enough permissions")
        return user
    return checker
