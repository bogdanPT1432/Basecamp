import os
from datetime import datetime, timedelta, timezone

import jwt
from dotenv import load_dotenv
from fastapi import Cookie, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_session
from models import User

load_dotenv()

SECRET_KEY = os.getenv("SECRET_KEY", "super_secret_basecamp_key_2026_change_me")
ALGORITHM = "HS256"
TOKEN_EXPIRE_HOURS = 72


def create_access_token(user_id: int, is_admin: bool) -> str:
    payload = {
        "user_id": user_id,
        "role": "admin" if is_admin else "user",
        "exp": datetime.now(timezone.utc) + timedelta(hours=TOKEN_EXPIRE_HOURS),
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


async def get_current_user(
    access_token: str | None = Cookie(default=None),
    session: AsyncSession = Depends(get_session),
) -> User | None:
    """Повертає об'єкт User із БД або None, якщо користувач не залогінений."""
    if not access_token:
        return None
    try:
        payload = jwt.decode(access_token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = payload.get("user_id")
        if user_id is None:
            return None
    except jwt.PyJWTError:
        return None

    result = await session.execute(select(User).where(User.id == user_id))
    return result.scalar_one_or_none()


async def require_user(current_user: User | None = Depends(get_current_user)) -> User:
    """Пускає тільки авторизованих користувачів."""
    if not current_user:
        raise HTTPException(
            status_code=status.HTTP_303_SEE_OTHER,
            headers={"Location": "/login?error=Увійдіть у систему"},
        )
    return current_user


async def require_admin(current_user: User = Depends(require_user)) -> User:
    """Пускає тільки адміністраторів."""
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Доступ заборонено: потрібні права адміністратора")
    return current_user