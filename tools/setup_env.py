"""Fills in your .env file with your API keys, on YOUR computer.

Run it with setup-keys.bat (or: py tools\\setup_env.py). It asks for each key, checks that it looks right, and writes the .env file.
Secrets are typed hidden, are never printed back, and never leave your machine. The .env file is excluded from Git by .gitignore.
Press Enter on any question to keep the current value (or skip an optional key)."""
import getpass
import re
import shutil
from pathlib import Path

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parent.parent
ENV, EXAMPLE = ROOT / ".env", ROOT / ".env.example"

# name, question, hidden typing, pattern the value must match (None = no check)
FIELDS = [
    ("CLERK_PUBLISHABLE_KEY", "Clerk publishable key (starts with pk_test_ or pk_live_)", False, r"^pk_(test|live)_[A-Za-z0-9+/=_-]+$"),
    ("GOOGLE_CLIENT_ID", "Google client ID (ends with .apps.googleusercontent.com)", False, r"^[0-9]+-[a-z0-9]+\.apps\.googleusercontent\.com$"),
    ("GOOGLE_CLIENT_SECRET", "Google client secret (starts with GOCSPX-), typing is hidden", True, r"^GOCSPX-[A-Za-z0-9_-]+$"),
    ("INSTAGRAM_APP_ID", "OPTIONAL Instagram App ID (numbers only, from the Instagram login settings)", False, r"^[0-9]+$"),
    ("INSTAGRAM_APP_SECRET", "OPTIONAL Instagram App secret, typing is hidden", True, None),
    ("FACEBOOK_APP_ID", "OPTIONAL Facebook App ID (numbers only)", False, r"^[0-9]+$"),
    ("FACEBOOK_APP_SECRET", "OPTIONAL Facebook App secret, typing is hidden", True, None),
]


def read_env() -> list[str]:
    if not ENV.exists():
        shutil.copy(EXAMPLE, ENV)
    return ENV.read_text().splitlines()


def current(lines: list[str], name: str) -> str:
    for line in lines:
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip()
    return ""


def put(lines: list[str], name: str, value: str) -> None:
    for i, line in enumerate(lines):
        if line.startswith(f"{name}="):
            lines[i] = f"{name}={value}"
            return
    lines.append(f"{name}={value}")


def ask(question: str, hidden: bool, pattern: str | None, already: bool) -> str:
    hint = " [already set, Enter keeps it]" if already else " [Enter to skip]"
    while True:
        raw = (getpass.getpass if hidden else input)(f"\n{question}{hint}\n> ").strip().strip("\"'")
        if not raw:
            return ""
        if pattern is None or re.match(pattern, raw):
            return raw
        print("That does not look right. Check you copied the whole value, or press Enter to skip.")


def main() -> None:
    lines = read_env()
    changed = []
    for name, question, hidden, pattern in FIELDS:
        value = ask(question, hidden, pattern, bool(current(lines, name)))
        if value:
            put(lines, name, value)
            changed.append(name)
    if not current(lines, "TOKEN_ENCRYPTION_KEY"):
        put(lines, "TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
        changed.append("TOKEN_ENCRYPTION_KEY (created for you)")
    ENV.write_text("\n".join(lines) + "\n")
    print("\nDone. Saved to .env on this computer only.")
    print("Updated: " + (", ".join(changed) if changed else "nothing"))
    missing = [name for name, *_ in FIELDS[:3] if not current(lines, name)]
    if missing:
        print("Still missing (needed for sign-in and YouTube): " + ", ".join(missing))
    print("Restart the backend (close start-backend.bat and open it again) so it reads the new values.")


if __name__ == "__main__":
    main()
