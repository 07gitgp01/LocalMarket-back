"""Interface publique du module users, seule porte d'entrée pour les autres modules.

Elle renvoie des DTO immuables, jamais des modèles ORM : le jour où le module
devient un service séparé, cette façade sera réimplémentée par un client HTTP
sans changer les appelants.
"""

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.users.models import User


@dataclass(frozen=True, slots=True)
class UserSummary:
    id: int
    first_name: str
    last_name: str
    email: str
    phone: str
    avatar: str | None
    role: str

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()


def _to_summary(user: User) -> UserSummary:
    return UserSummary(
        id=user.id,
        first_name=user.first_name,
        last_name=user.last_name,
        email=user.email,
        phone=user.phone,
        avatar=user.avatar,
        role=user.role,
    )


async def get_user_summaries(session: AsyncSession, user_ids: set[int]) -> dict[int, UserSummary]:
    if not user_ids:
        return {}
    rows = await session.scalars(select(User).where(User.id.in_(user_ids)))
    return {u.id: _to_summary(u) for u in rows}


async def get_user_summary(session: AsyncSession, user_id: int) -> UserSummary | None:
    user = await session.get(User, user_id)
    return _to_summary(user) if user else None


async def get_admin_ids(session: AsyncSession) -> list[int]:
    return list(await session.scalars(select(User.id).where(User.role == "admin")))


async def count_users_by_role(session: AsyncSession) -> dict[str, int]:
    rows = await session.execute(select(User.role, func.count()).group_by(User.role))
    return {role: count for role, count in rows.all()}


async def set_role(session: AsyncSession, user_id: int, role: str) -> None:
    """Utilisé par vendors lorsqu'une candidature est approuvée."""
    user = await session.get(User, user_id)
    if user and user.role != "admin":
        user.role = role
