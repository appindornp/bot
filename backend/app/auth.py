"""
JWT-based auth for the Next.js portal — replaces the single shared /admin
Basic Auth login for anything a real business owner or agent logs into.
A User optionally belongs to one Client (null client_id = platform
superadmin, who can see every business).
"""

import datetime

import bcrypt
import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.models import User

JWT_ALGORITHM = "HS256"
JWT_EXPIRES_HOURS = 24 * 7  # a week-long portal session, not a banking app

_bearer_scheme = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(password.encode(), password_hash.encode())


def create_access_token(user_id: int) -> str:
    payload = {
        "sub": str(user_id),
        "exp": datetime.datetime.utcnow() + datetime.timedelta(hours=JWT_EXPIRES_HOURS),
    }
    return jwt.encode(payload, settings.secret_key, algorithm=JWT_ALGORITHM)


def create_oauth_state_token(client_id: int) -> str:
    """Short-lived, signed token carrying which business initiated a Meta
    OAuth connect attempt (app/meta_client.py) — verified on callback so
    we know which Client's Channels to attach the resulting Pages to,
    without trusting an unsigned query param."""
    payload = {
        "client_id": client_id,
        "purpose": "meta_oauth",
        "exp": datetime.datetime.utcnow() + datetime.timedelta(minutes=15),
    }
    return jwt.encode(payload, settings.secret_key, algorithm=JWT_ALGORITHM)


def verify_oauth_state_token(token: str) -> int:
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[JWT_ALGORITHM])
        if payload.get("purpose") != "meta_oauth":
            raise ValueError("wrong token purpose")
        return int(payload["client_id"])
    except (jwt.PyJWTError, KeyError, ValueError) as e:
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state") from e


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        payload = jwt.decode(credentials.credentials, settings.secret_key, algorithms=[JWT_ALGORITHM])
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    user = db.query(User).filter_by(id=user_id).first()
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    return user
