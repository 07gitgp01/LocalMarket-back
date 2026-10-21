"""Crée (ou promeut) un compte administrateur.

    python -m scripts.create_admin --email admin@localmarket.bf --first-name Awa --last-name Kaboré

Le mot de passe est demandé de manière masquée (ou lu dans ADMIN_PASSWORD).
"""

import argparse
import asyncio
import getpass
import os

from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.security import hash_password
from app.modules.registry import import_models
from app.modules.users.models import User


async def main(email: str, first_name: str, last_name: str, phone: str) -> None:
    import_models()
    password = os.environ.get("ADMIN_PASSWORD") or getpass.getpass("Mot de passe (12 caractères min.) : ")
    if len(password) < 12:
        raise SystemExit("Mot de passe trop court (12 caractères minimum pour un administrateur).")
    async with SessionLocal() as session:
        user = await session.scalar(select(User).where(User.email == email.lower()))
        if user:
            user.role, user.status, user.password_hash = "admin", "active", hash_password(password)
            action = "promu administrateur"
        else:
            session.add(
                User(
                    email=email.lower(),
                    password_hash=hash_password(password),
                    first_name=first_name,
                    last_name=last_name,
                    phone=phone,
                    role="admin",
                    status="active",
                )
            )
            action = "créé"
        await session.commit()
    print(f"Compte {email} {action}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", required=True)
    parser.add_argument("--first-name", default="Admin")
    parser.add_argument("--last-name", default="LocalMarket")
    parser.add_argument("--phone", default="+226 00 00 00 00")
    a = parser.parse_args()
    asyncio.run(main(a.email, a.first_name, a.last_name, a.phone))
