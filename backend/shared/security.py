from __future__ import annotations

import hashlib
from passlib.context import CryptContext

pwd_context = CryptContext(
    schemes=["bcrypt_sha256"], 
    deprecated="auto"
)

def _hash_pre_bcrypt(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()

def hash_password(password: str) -> str:
    safe_password = _hash_pre_bcrypt(password)
    return pwd_context.hash(safe_password)

def verify_password(plain_password: str, hashed_password: str) -> bool:
    safe_password = _hash_pre_bcrypt(plain_password)
    return pwd_context.verify(safe_password, hashed_password)

