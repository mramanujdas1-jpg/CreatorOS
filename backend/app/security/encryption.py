"""Encrypts social media tokens before they are stored. Tokens in the database are unreadable without TOKEN_ENCRYPTION_KEY,
which lives only in the .env file (never in the database, the frontend or Git)."""
from cryptography.fernet import Fernet, InvalidToken

from ..config import settings


class EncryptionNotConfigured(Exception):
    pass


def _configured_key() -> str:
    return settings.token_encryption_key


def _fernet() -> Fernet:
    key = _configured_key()
    if not key:
        raise EncryptionNotConfigured("TOKEN_ENCRYPTION_KEY is not set.")
    try:
        return Fernet(key.encode())
    except ValueError as error:
        raise EncryptionNotConfigured("TOKEN_ENCRYPTION_KEY is not a valid key.") from error


def encrypt(text: str) -> str:
    return _fernet().encrypt(text.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as error:
        raise ValueError("Stored token cannot be decrypted with the current key.") from error
