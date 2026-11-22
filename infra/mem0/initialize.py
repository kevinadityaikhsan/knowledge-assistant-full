"""Create the Mem0 metadata schema and initial administrator."""

from alembic import command
from alembic.config import Config
from auth import hash_password
from db import SessionLocal
from models import User
from sqlalchemy import select

from knowledge_assistant.settings import settings


def main() -> None:
    command.upgrade(Config("/opt/mem0server/alembic.ini"), "head")
    if not settings.mem0_admin_password:
        raise RuntimeError("MEM0_ADMIN_PASSWORD must be set")
    with SessionLocal() as session:
        if session.scalar(select(User).limit(1)) is None:
            session.add(
                User(
                    name=settings.first_admin_name,
                    email=settings.first_admin_email.strip().lower(),
                    password_hash=hash_password(settings.mem0_admin_password),
                    role="admin",
                )
            )
            session.commit()


if __name__ == "__main__":
    main()
