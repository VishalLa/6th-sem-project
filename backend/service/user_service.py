from __future__ import annotations

from typing import Any, Mapping, Optional

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.session import DatabaseManager
from database.tables.user import User


class UserService:
    """Synchronous user creation, lookup, and password verification."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self.db_manager = db_manager

    @staticmethod
    def _payload_values(payload: Any) -> dict[str, Any]:
        if hasattr(payload, "model_dump"):
            values = payload.model_dump()
        elif isinstance(payload, Mapping):
            values = dict(payload)
        else:
            raise TypeError("payload must be a mapping or a Pydantic model")

        if "email_id" in values and "email" not in values:
            values["email"] = values.pop("email_id")
        return values
    

    @staticmethod
    def _normalize_email(email: str) -> str:
        return email.strip().lower()


    def create_new_user(self, payload: Any) -> User:
        """Create a user from a mapping or Pydantic model."""
        values = self._payload_values(payload)
        password = values.pop("password", None)
        email = values.get("email")
        if not isinstance(email, str) or not email.strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="A valid email is required",
            )
        if not isinstance(password, str) or not password:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="A password is required",
            )

        values["email"] = self._normalize_email(email)
        allowed_fields = {"email", "first_name", "last_name", "phone_no"}
        user_values = {key: value for key, value in values.items() if key in allowed_fields}
        missing = [
            field
            for field in ("first_name", "phone_no")
            if not isinstance(user_values.get(field), str) or not user_values[field].strip()
        ]
        if missing:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Required user fields are missing: {', '.join(missing)}",
            )

        def create(db: Session) -> User:
            existing = db.scalar(
                select(User).where(func.lower(User.email) == user_values["email"])
            )
            if existing is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="A user with this email already exists",
                )

            user = User(password=password, **user_values)
            db.add(user)
            db.flush()
            return user

        try:
            return self.db_manager.run(create)
        except HTTPException:
            raise
        except IntegrityError as exc:
            # The unique index protects against concurrent duplicate registrations.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Could not create user; the email may already be registered",
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to create user",
            ) from exc


    def create_new_user_(self, payload: Any) -> User:
        """Compatibility alias for the previous service method name."""
        return self.create_new_user(payload)


    def get_user(self, email: str) -> Optional[User]:
        normalized_email = self._normalize_email(email)

        def load(db: Session) -> Optional[User]:
            return db.scalar(
                select(User).where(func.lower(User.email) == normalized_email)
            )

        return self.db_manager.run(load)


    def get_user_by_id(self, user_id: str) -> Optional[User]:
        return self.db_manager.run(lambda db: db.get(User, user_id))


    def authenticate_user(self, email: str, password: str) -> Optional[User]:
        """Return the matching user when the supplied password is correct."""
        user = self.get_user(email)
        if user is None or not user.check_password(password):
            return None
        return user
