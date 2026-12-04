"""
Minimal but real authentication: bcrypt-hashed password, JWT session tokens.

Single-owner model for now (you are the only user of your own camera system) —
a users table could be added later for multi-user/shared access.
"""
import os
import json
from datetime import datetime, timedelta, timezone

from passlib.context import CryptContext
from jose import jwt, JWTError
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "auth_config.json")
SECRET_KEY = os.environ.get("CCTV_JWT_SECRET")  # must be set in production (see README)
ALGORITHM = "HS256"
TOKEN_EXPIRE_HOURS = 12

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)


def _ensure_secret():
    global SECRET_KEY
    if SECRET_KEY:
        return SECRET_KEY
    # Dev convenience fallback: generate & persist a local secret so restarts
    # don't invalidate every session. In production, set CCTV_JWT_SECRET yourself.
    path = os.path.join(os.path.dirname(__file__), "..", "data", ".jwt_secret")
    if os.path.exists(path):
        with open(path) as f:
            SECRET_KEY = f.read().strip()
    else:
        SECRET_KEY = os.urandom(32).hex()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(SECRET_KEY)
    return SECRET_KEY


def is_owner_configured():
    return os.path.exists(CONFIG_PATH)


def set_owner_password(password):
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    hashed = pwd_context.hash(password)
    with open(CONFIG_PATH, "w") as f:
        json.dump({"password_hash": hashed}, f)


def verify_owner_password(password):
    if not is_owner_configured():
        return False
    with open(CONFIG_PATH) as f:
        cfg = json.load(f)
    return pwd_context.verify(password, cfg["password_hash"])


def create_access_token():
    _ensure_secret()
    expire = datetime.now(timezone.utc) + timedelta(hours=TOKEN_EXPIRE_HOURS)
    payload = {"sub": "owner", "exp": expire}
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def get_current_user(token: str = Depends(oauth2_scheme)):
    _ensure_secret()
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired session, please log in again.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if not token:
        raise credentials_exception
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        if payload.get("sub") != "owner":
            raise credentials_exception
    except JWTError:
        raise credentials_exception
    return "owner"
