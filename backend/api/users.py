from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from api.auth import get_current_user
from app.rate_limit import rate_limit
from database.tables.user import User

router = APIRouter(prefix="/users", tags=["Users"])


@router.get("/me")
@rate_limit("normal")
def get_my_profile(
    request: Request, 
    user: User = Depends(get_current_user)
) -> dict:
    return {
        "user_id": user.user_id,
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "phone_no": user.phone_no,
    }
