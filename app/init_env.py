"""Initialize local development secrets without printing or overwriting them."""

import secrets
from pathlib import Path

from cryptography.fernet import Fernet

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    template = (root / ".env.example").read_text(encoding="utf-8")
    values = template.replace("CREDENTIAL_KEY=", "CREDENTIAL_KEY=" + Fernet.generate_key().decode())
    values = values.replace("JOB_SECRET=", "JOB_SECRET=" + secrets.token_urlsafe(32))
    values = values.replace("OPS_ACCESS_TOKEN=", "OPS_ACCESS_TOKEN=" + secrets.token_urlsafe(32))
    try:
        with (root / ".env").open("x", encoding="utf-8") as dest:
            dest.write(values)
        (root / ".env").chmod(0o600)
    except FileExistsError:
        print("Existing .env left unchanged.")
