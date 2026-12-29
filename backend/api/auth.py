from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from jose import JWTError, jwt
from fastapi import Request
from pydantic import BaseModel, EmailStr, Field

from app.rate_limit import rate_limit
from config import getSettings
from database.tables.user import User
from service.tasks.create_celery import get_worker_db_manager
from service.user_service import UserService

router = APIRouter(prefix="/auth", tags=["Authentication"])
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")


class RegistrationRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=256)
    first_name: str = Field(min_length=1, max_length=36)
    last_name: str | None = Field(default=None, max_length=36)
    phone_no: str = Field(min_length=1, max_length=15)


def create_access_token(subject: str, *, expires_minutes: int = 60) -> str:
    settings = getSettings()
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "sub": subject, 
            "iat": now, 
            "exp": now + timedelta(minutes=expires_minutes)
        },
        settings.JWT_SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )


def decode_access_token(token: str) -> dict[str, Any]:
    settings = getSettings()
    return jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.ALGORITHM])


def get_current_user(request: Request, token: str = Depends(oauth2_scheme)) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        user_id = decode_access_token(token).get("sub")
    except JWTError as exc:
        raise unauthorized from exc
    
    if not user_id:
        raise unauthorized
    
    user = UserService(get_worker_db_manager()).get_user_by_id(str(user_id))
    if user is None:
        raise unauthorized
    
    request.state.user_id = user.user_id
    return user


@router.post("/login")
@rate_limit("auth")
def login(
    request: Request, 
    form: OAuth2PasswordRequestForm = Depends()
) -> dict[str, str]:
    user = UserService(get_worker_db_manager()).authenticate_user(form.username, form.password)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return {
        "access_token": create_access_token(user.user_id), 
        "token_type": "bearer"
    }


@router.post("/register", status_code=status.HTTP_201_CREATED)
@rate_limit("auth")
def register(
    request: Request, 
    payload: RegistrationRequest
) -> dict[str, str]:
    user = UserService(get_worker_db_manager()).create_new_user(payload)
    return {
        "user_id": user.user_id, 
        "email": user.email or ""
    }


@router.post("/logout")
@rate_limit("auth")
def logout(request: Request) -> dict[str, str]:
    # Access tokens are stateless; the client must discard its bearer token.
    return {"message": "Logout successful; discard the access token on the client."}
