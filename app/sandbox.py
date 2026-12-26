"""Windows-friendly setup for a dedicated organizer sandbox. Never print credentials."""

import argparse
import asyncio
import re
import secrets
import sys
from pathlib import Path

import httpx
from dotenv import dotenv_values, set_key

from .db import Vault, connect, uid
from .demo import SAMPLES
from .outbox import EVENTS
from .tms import BASE, TMS, Rejected, Unavailable
from .workflow import REASONS

ROOT = Path(__file__).resolve().parents[1]


class SetupError(Exception):
    pass


def shipment_number(value):
    if value is None:
        return None
    if value == "":
        value = input("Paste the shipment AWB shown in the sandbox queue and press Enter: ")
    value = value.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", value) or value.upper() in {
        "AWB",
        "YOUR_AWB",
        "PRINTED_AWB",
        "AWB_HERE",
        "YOUR_AWB_HERE",
    }:
        raise SetupError("Use the actual shipment number from the sandbox queue. No request sent.")
    if value.upper() in {f"DL-{row[0]}" for row in SAMPLES}:
        raise SetupError("That is a practice number. Use the AWB from the sandbox queue.")
    return value


def rejection(status):
    hint = {
        401: "Check the dedicated POLL_TMS_KEY in the root .env.",
        403: "Verify that this AWB belongs to your sandbox tenant.",
        404: "Shipment not found. Copy the AWB from the same sandbox tenant.",
        422: "Check the shipment number or synthetic NDR parameters.",
    }.get(status, "Check the sandbox queue before repeating any action.")
    return f"TMS rejected the request (HTTP {status}). {hint}"


async def run(args):
    args.check = shipment_number(args.check)
    path = ROOT / ".env"
    if not path.is_file():
        raise SetupError("Initialize .env with python -m app.init_env first.")
    values = dotenv_values(path)
    if not all(values.get(k) for k in ("CREDENTIAL_KEY", "DATABASE_URL")):
        raise SetupError("Complete the database configuration first.")
    key = values.get("POLL_TMS_KEY")
    async with httpx.AsyncClient(timeout=15, follow_redirects=False) as http:
        if not key:
            if args.check:
                raise SetupError("No sandbox configured.")
            # Never automatically repeat a tenant creation after an ambiguous error.
            response = await http.post(
                BASE + "sandbox/tenants", json={"name": "NDR desk " + uid()[:8]}
            )
            response.raise_for_status()
            key = response.json()["api_key"]
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", key):
                raise ValueError()
            set_key(path, "POLL_TMS_KEY", key, quote_mode="never")
            print("Created a dedicated tenant and saved POLL_TMS_KEY in .env.")
        if not args.check and not values.get("OPS_ACCESS_TOKEN"):
            set_key(path, "OPS_ACCESS_TOKEN", secrets.token_urlsafe(32), quote_mode="never")
            print("Generated OPS_ACCESS_TOKEN in .env.")
        if not args.check and len(values.get("OPS_ACCESS_TOKEN") or "x" * 32) < 32:
            raise SetupError("Use a random OPS_ACCESS_TOKEN with at least 32 characters.")
        engine, db = connect(values["DATABASE_URL"])
        try:
            client = await TMS.register(db, Vault(values["CREDENTIAL_KEY"]), http, key)
            if args.check:
                obj = await client.shipment(args.check)
                events = [r.get("event") for r in obj["timeline"]]
                print("Shipment status", obj.get("status"))
                for action, event in EVENTS.items():
                    if event in events:
                        print(action, "events", events.count(event))
                if nxt := obj.get("next_attempt"):
                    print("Next attempt", nxt.get("date"), nxt.get("slot"))
                return
            print(
                "Requesting one synthetic NDR. If interrupted, check the open feed before creating another."
            )
            row = await client.request(
                "sandbox/ndr",
                key=uid(),
                body={
                    "reason_code": args.reason,
                    "language": args.language,
                    "customer_name": "Synthetic Test",
                },
            )
            print("Open this AWB in the sandbox desk:", row["awb"])
        finally:
            await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reason", choices=sorted(REASONS), default="CUSTOMER_NOT_REACHABLE")
    parser.add_argument("--language", choices=["en", "hi", "hinglish", "ta"], default="en")
    parser.add_argument(
        "--check", nargs="?", const="", help="Read one AWB without creating a shipment"
    )
    args = parser.parse_args()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    try:
        asyncio.run(run(args))
    except Rejected as e:
        sys.exit(rejection(e.status))
    except (EOFError, KeyboardInterrupt):
        sys.exit("Cancelled.")
    except SetupError as e:
        sys.exit(str(e))
    except Unavailable as e:
        sys.exit(
            f"TMS unavailable. Wait at least {e.delay}s. Check the feed before repeating creation."
        )
    except Exception as e:  # noqa: BLE001 - do not echo secrets from provider errors
        sys.exit(
            f"Setup failed ({type(e).__name__}). Check .env, migrations and connectivity. Do not share credentials."
        )
