"""Adds TOKEN_ENCRYPTION_KEY to the .env file if it is missing. This key encrypts social media tokens in the database.
Keep it safe: if it is lost, connected accounts must be linked again. Never share it or commit it to Git."""
from pathlib import Path

from cryptography.fernet import Fernet

env = Path(__file__).resolve().parent.parent / ".env"
text = env.read_text() if env.exists() else ""
if "TOKEN_ENCRYPTION_KEY=" in text and any(line.startswith("TOKEN_ENCRYPTION_KEY=") and line.split("=", 1)[1].strip() for line in text.splitlines()):
    print("TOKEN_ENCRYPTION_KEY is already set. Nothing changed.")
else:
    lines = [line for line in text.splitlines() if not line.startswith("TOKEN_ENCRYPTION_KEY=")]
    lines.append(f"TOKEN_ENCRYPTION_KEY={Fernet.generate_key().decode()}")
    env.write_text("\n".join(lines) + "\n")
    print("Created TOKEN_ENCRYPTION_KEY in .env")
