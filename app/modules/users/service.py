from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.events import bus
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, UnauthorizedError
from app.core.logging import get_logger
from app.core.schemas import PageParams
from app.core.security import create_token, decode_token, hash_password, verify_password
from app.modules.users import events
from app.modules.users.models import Address, RefreshToken, User
from app.modules.users.schemas import (
    AddressIn,
    AddressUpdate,
    AdminUserUpdate,
    ProfileUpdate,
    RegisterIn,
)

logger = get_logger(__name__)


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

    # --- Jetons ------------------------------------------------------------------
    async def issue_tokens(self, user: User, *, family: str | None = None, user_agent: str | None = None) -> dict:
        """Émet une paire access/refresh ; le refresh est enregistré pour pouvoir être révoqué."""
        jti = uuid.uuid4().hex
        self.session.add(
            RefreshToken(
                jti=jti,
                family=family or uuid.uuid4().hex,
                user_id=user.id,
                expires_at=datetime.now(UTC) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
                user_agent=(user_agent or "")[:300] or None,
            )
        )
        await self.session.commit()
        return {
            "access_token": create_token(user.id, "access", {"role": user.role, "email": user.email}),
            "refresh_token": create_token(user.id, "refresh", jti=jti),
            "token_type": "bearer",
            "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            "user": user,
        }

    async def refresh(self, refresh_token: str, user_agent: str | None = None) -> dict:
        """Rotation : le jeton présenté est révoqué et remplacé. Un rejeu révoque toute la famille."""
        payload = decode_token(refresh_token, "refresh")
        stored = await self.session.scalar(select(RefreshToken).where(RefreshToken.jti == payload.get("jti")))
        if stored is None:
            raise UnauthorizedError("Session inconnue", code="token_invalid")
        if stored.revoked_at is not None:
            await self._revoke(RefreshToken.family == stored.family)
            logger.warning("auth.refresh_token_reuse", user_id=stored.user_id, family=stored.family)
            raise UnauthorizedError("Session révoquée, veuillez vous reconnecter", code="token_reused")
        user = await self.session.get(User, stored.user_id)
        if user is None:
            raise UnauthorizedError("Compte introuvable", code="token_invalid")
        self._ensure_active(user)
        stored.revoked_at = datetime.now(UTC)
        return await self.issue_tokens(user, family=stored.family, user_agent=user_agent)

    async def logout(self, refresh_token: str) -> None:
        """Révoque la session (famille) du refresh token. Idempotent, sans fuite d'information."""
        try:
            payload = decode_token(refresh_token, "refresh")
        except UnauthorizedError:
            return
        stored = await self.session.scalar(select(RefreshToken).where(RefreshToken.jti == payload.get("jti")))
        if stored is not None:
            await self._revoke(RefreshToken.family == stored.family)

    async def logout_everywhere(self, user_id: int) -> None:
        await self._revoke(RefreshToken.user_id == user_id)

    async def _revoke(self, condition) -> None:
        await self.session.execute(
            update(RefreshToken)
            .where(condition, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=datetime.now(UTC))
        )
        await self.session.commit()

    async def change_password(self, user_id: int, current: str, new: str) -> User:
        user = await self.get(user_id)
        if not verify_password(current, user.password_hash):
            raise UnauthorizedError("Mot de passe actuel incorrect", code="invalid_credentials")
        user.password_hash = hash_password(new)
        await self.session.commit()
        await self.logout_everywhere(user_id)  # les autres appareils sont déconnectés
        return user

    async def request_password_reset(self, email: str) -> None:
        user = await self.get_by_email(email)
        if user is None or user.status in ("suspended", "inactive"):
            return  # pas d'énumération des comptes
        # L'empreinte du mot de passe courant rend le lien inutilisable une fois le mot de passe changé.
        token = create_token(user.id, "reset", {"pwd": user.password_hash[-16:]})
        await bus.publish(
            events.PASSWORD_RESET_REQUESTED,
            user_id=user.id,
            email=user.email,
            first_name=user.first_name,
            reset_url=f"{settings.FRONTEND_URL}/auth/reset-password?token={token}",
        )

    async def reset_password(self, token: str, new_password: str) -> None:
        payload = decode_token(token, "reset")
        user = await self.session.get(User, int(payload["sub"]))
        if user is None or payload.get("pwd") != user.password_hash[-16:]:
            raise UnauthorizedError("Lien de réinitialisation invalide ou déjà utilisé", code="token_invalid")
        self._ensure_active(user)
        user.password_hash = hash_password(new_password)
        await self.session.commit()
        await self.logout_everywhere(user.id)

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
