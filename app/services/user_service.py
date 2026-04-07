from __future__ import annotations

import logging

from sqlalchemy.exc import IntegrityError

from app.models.user import User
from app.services.database_service import get_db_session

logger = logging.getLogger(__name__)


def get_user_by_email(email: str) -> User | None:
    """Return the User with the given *email*, or ``None`` if not found."""
    session = get_db_session()
    try:
        return session.query(User).filter(User.email == email).first()
    except Exception as exc:
        logger.error("Error fetching user by email %s: %s", email, exc)
        return None
    finally:
        session.close()


def create_user(name: str, email: str, hashed_password: str) -> User:
    """Insert a new User row and return the persisted object.

    Raises ``ValueError`` if the email is already registered.
    """
    session = get_db_session()
    try:
        user = User(name=name, email=email, hashed_password=hashed_password)
        session.add(user)
        session.commit()
        session.refresh(user)
        logger.info("Created new user: %s", email)
        return user
    except IntegrityError:
        session.rollback()
        raise ValueError(f"Email '{email}' is already registered")
    except Exception as exc:
        session.rollback()
        logger.error("Error creating user %s: %s", email, exc)
        raise
    finally:
        session.close()
