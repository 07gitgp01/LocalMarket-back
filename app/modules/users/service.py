from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.events import bus
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, UnauthorizedError
from app.core.schemas import PageParams
from app.core.security import create_token, decode_token, hash_password, verify_password
from app.modules.users import events
from app.modules.users.models import Address, User
from app.modules.users.schemas import (
    AddressIn,
    AddressUpdate,
    AdminUserUpdate,
    ProfileUpdate,
    RegisterIn,
)


def issue_tokens(user: User) -> dict:
    claims = {"role": user.role, "email": user.email}
    return {
        "access_token": create_token(user.id, "access", claims),
        "refresh_token": create_token(user.id, "refresh"),
        "token_type": "bearer",
        "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "user": user,
    }


class UserService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # --- Lecture -------------------------------------------------------------
    async def get(self, user_id: int) -> User:
        user = await self.session.get(User, user_id)
        if user is None:
            raise NotFoundError("Utilisateur introuvable")
        return user

    async def get_by_email(self, email: str) -> User | None:
        return await self.session.scalar(select(User).where(User.email == email.lower()))

    async def list(
        self, params: PageParams, role: str | None = None, status: str | None = None, q: str | None = None
    ) -> tuple[list[User], int]:
        stmt = select(User)
        if role:
            stmt = stmt.where(User.role == role)
        if status:
            stmt = stmt.where(User.status == status)
        if q:
            like = f"%{q.lower()}%"
            stmt = stmt.where(
                or_(
                    func.lower(User.email).like(like),
                    func.lower(User.first_name).like(like),
                    func.lower(User.last_name).like(like),
                )
            )
        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = await self.session.scalars(
            stmt.order_by(User.created_at.desc(), User.id.desc()).offset(params.offset).limit(params.size)
        )
        return list(rows), total or 0

    # --- Authentification ----------------------------------------------------
    async def register(self, data: RegisterIn) -> User:
        if await self.get_by_email(data.email):
            raise ConflictError("Un compte existe déjà avec cet e-mail", code="email_taken")
        user = User(
            email=data.email,
            password_hash=hash_password(data.password),
            first_name=data.first_name,
            last_name=data.last_name,
            phone=data.phone,
            role=data.role,
            status="active",
        )
        self.session.add(user)
        await self.session.commit()
        await self.session.refresh(user, ["addresses"])
        await bus.publish(
            events.USER_REGISTERED,
            user_id=user.id,
            email=user.email,
            first_name=user.first_name,
            phone=user.phone,
            role=user.role,
            shop_name=data.shop_name,
            tax_id=data.tax_id,
        )
        return user

    async def authenticate(self, email: str, password: str) -> User:
        user = await self.get_by_email(email)
        if user is None or not verify_password(password, user.password_hash):
            raise UnauthorizedError("E-mail ou mot de passe incorrect", code="invalid_credentials")
        self._ensure_active(user)
        user.last_login = datetime.now(UTC)
        await self.session.commit()
        return user

    async def refresh(self, refresh_token: str) -> User:
        payload = decode_token(refresh_token, "refresh")
        user = await self.session.get(User, int(payload["sub"]))
        if user is None:
            raise UnauthorizedError("Compte introuvable", code="token_invalid")
        self._ensure_active(user)
        return user

    async def change_password(self, user_id: int, current: str, new: str) -> None:
        user = await self.get(user_id)
        if not verify_password(current, user.password_hash):
            raise UnauthorizedError("Mot de passe actuel incorrect", code="invalid_credentials")
        user.password_hash = hash_password(new)
        await self.session.commit()

    async def request_password_reset(self, email: str) -> None:
        user = await self.get_by_email(email)
        if user is None:
            return  # pas d'énumération des comptes
        token = create_token(user.id, "access", {"role": user.role, "purpose": "password_reset"})
        await bus.publish(events.PASSWORD_RESET_REQUESTED, user_id=user.id, email=user.email, reset_token=token)

    @staticmethod
    def _ensure_active(user: User) -> None:
        if user.status in ("suspended", "inactive"):
            raise ForbiddenError("Ce compte est désactivé", code="account_disabled")

    # --- Profil --------------------------------------------------------------
    async def update(self, user_id: int, data: ProfileUpdate | AdminUserUpdate) -> User:
        user = await self.get(user_id)
        for field, value in data.model_dump(exclude_unset=True).items():
            setattr(user, field, value)
        await self.session.commit()
        await self.session.refresh(user)
        return user

    async def delete(self, user_id: int, actor_id: int) -> None:
        if user_id == actor_id:
            raise ForbiddenError("Impossible de supprimer son propre compte administrateur")
        user = await self.get(user_id)
        await self.session.delete(user)
        await self.session.commit()

    # --- Adresses ------------------------------------------------------------
    async def add_address(self, user_id: int, data: AddressIn) -> Address:
        user = await self.get(user_id)
        address = Address(**data.model_dump())
        if not user.addresses:
            address.is_default = True
        if address.is_default:
            for other in user.addresses:
                other.is_default = False
        user.addresses.append(address)
        await self.session.commit()
        return address

    async def update_address(self, user_id: int, address_id: int, data: AddressUpdate) -> Address:
        user = await self.get(user_id)
        address = next((a for a in user.addresses if a.id == address_id), None)
        if address is None:
            raise NotFoundError("Adresse introuvable")
        changes = data.model_dump(exclude_unset=True)
        if changes.get("is_default"):
            for other in user.addresses:
                other.is_default = False
        for field, value in changes.items():
            setattr(address, field, value)
        await self.session.commit()
        return address

    async def delete_address(self, user_id: int, address_id: int) -> None:
        user = await self.get(user_id)
        address = next((a for a in user.addresses if a.id == address_id), None)
        if address is None:
            raise NotFoundError("Adresse introuvable")
        was_default = address.is_default
        user.addresses.remove(address)
        if was_default and user.addresses:
            user.addresses[0].is_default = True
        await self.session.commit()
