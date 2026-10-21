from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, get_principal, require_admin
from app.core.database import get_session
from app.core.exceptions import ForbiddenError
from app.core.rate_limit import rate_limit
from app.core.schemas import Message, Page, PageParams
from app.modules.users.schemas import (
    AddressIn,
    AddressOut,
    AddressUpdate,
    AdminUserUpdate,
    AuthOut,
    ChangePasswordIn,
    ForgotPasswordIn,
    LoginIn,
    ProfileUpdate,
    RefreshIn,
    RegisterIn,
    ResetPasswordIn,
    UserOut,
)
from app.modules.users.service import UserService

Session = Annotated[AsyncSession, Depends(get_session)]
CurrentUser = Annotated[Principal, Depends(get_principal)]

auth_router = APIRouter(prefix="/auth", tags=["auth"])
users_router = APIRouter(prefix="/users", tags=["users"])


UserAgent = Annotated[str | None, Header()]


@auth_router.post(
    "/register",
    response_model=AuthOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("register", 5, 3600))],
)
async def register(data: RegisterIn, session: Session, user_agent: UserAgent = None):
    service = UserService(session)
    user = await service.register(data)
    return await service.issue_tokens(user, user_agent=user_agent)


@auth_router.post("/login", response_model=AuthOut, dependencies=[Depends(rate_limit("login", 10, 300))])
async def login(data: LoginIn, session: Session, user_agent: UserAgent = None):
    service = UserService(session)
    user = await service.authenticate(data.email, data.password)
    return await service.issue_tokens(user, user_agent=user_agent)


@auth_router.post("/refresh", response_model=AuthOut, dependencies=[Depends(rate_limit("refresh", 30, 60))])
async def refresh(data: RefreshIn, session: Session, user_agent: UserAgent = None):
    return await UserService(session).refresh(data.refresh_token, user_agent=user_agent)


@auth_router.post("/logout", response_model=Message)
async def logout(data: RefreshIn, session: Session):
    """Révoque la session courante (le refresh token et sa famille)."""
    await UserService(session).logout(data.refresh_token)
    return Message(message="Déconnecté")


@auth_router.post("/logout-all", response_model=Message)
async def logout_all(principal: CurrentUser, session: Session):
    """Déconnecte tous les appareils de l'utilisateur."""
    await UserService(session).logout_everywhere(principal.id)
    return Message(message="Toutes les sessions ont été fermées")


@auth_router.get("/me", response_model=UserOut)
async def me(principal: CurrentUser, session: Session):
    return await UserService(session).get(principal.id)


@auth_router.post(
    "/change-password", response_model=AuthOut, dependencies=[Depends(rate_limit("change-password", 5, 900))]
)
async def change_password(
    data: ChangePasswordIn, principal: CurrentUser, session: Session, user_agent: UserAgent = None
):
    """Change le mot de passe, ferme les autres sessions et renvoie une nouvelle paire de jetons."""
    service = UserService(session)
    user = await service.change_password(principal.id, data.current_password, data.new_password)
    return await service.issue_tokens(user, user_agent=user_agent)


@auth_router.post(
    "/forgot-password",
    response_model=Message,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(rate_limit("forgot-password", 5, 3600))],
)
async def forgot_password(data: ForgotPasswordIn, session: Session):
    await UserService(session).request_password_reset(data.email)
    return Message(message="Si un compte existe, un e-mail de réinitialisation a été envoyé")


@auth_router.post(
    "/reset-password", response_model=Message, dependencies=[Depends(rate_limit("reset-password", 10, 3600))]
)
async def reset_password(data: ResetPasswordIn, session: Session):
    await UserService(session).reset_password(data.token, data.new_password)
    return Message(message="Mot de passe réinitialisé, vous pouvez vous connecter")


# --- Profil courant ----------------------------------------------------------
@users_router.patch("/me", response_model=UserOut)
async def update_me(data: ProfileUpdate, principal: CurrentUser, session: Session):
    return await UserService(session).update(principal.id, data)


@users_router.get("/me/addresses", response_model=list[AddressOut])
async def list_my_addresses(principal: CurrentUser, session: Session):
    return (await UserService(session).get(principal.id)).addresses


@users_router.post("/me/addresses", response_model=AddressOut, status_code=status.HTTP_201_CREATED)
async def add_my_address(data: AddressIn, principal: CurrentUser, session: Session):
    return await UserService(session).add_address(principal.id, data)


@users_router.patch("/me/addresses/{address_id}", response_model=AddressOut)
async def update_my_address(address_id: int, data: AddressUpdate, principal: CurrentUser, session: Session):
    return await UserService(session).update_address(principal.id, address_id, data)


@users_router.delete("/me/addresses/{address_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_address(address_id: int, principal: CurrentUser, session: Session):
    await UserService(session).delete_address(principal.id, address_id)


# --- Administration ----------------------------------------------------------
@users_router.get("", response_model=Page[UserOut], dependencies=[Depends(require_admin)])
async def list_users(
    session: Session,
    params: Annotated[PageParams, Depends()],
    role: str | None = None,
    status_: Annotated[str | None, Query(alias="status")] = None,
    q: str | None = None,
):
    items, total = await UserService(session).list(params, role=role, status=status_, q=q)
    return Page.build(items, total, params)


@users_router.get("/{user_id}", response_model=UserOut)
async def get_user(user_id: int, principal: CurrentUser, session: Session):
    if principal.id != user_id and not principal.is_admin:
        raise ForbiddenError("Accès refusé")
    return await UserService(session).get(user_id)


@users_router.patch("/{user_id}", response_model=UserOut, dependencies=[Depends(require_admin)])
async def admin_update_user(user_id: int, data: AdminUserUpdate, session: Session):
    return await UserService(session).update(user_id, data)


@users_router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(user_id: int, principal: Annotated[Principal, Depends(require_admin)], session: Session):
    await UserService(session).delete(user_id, principal.id)
