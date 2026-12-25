"""Opt-in, isolated sandbox test. Creates one synthetic NDR and one re-attempt."""

import asyncio
import os
import sys
from datetime import timedelta

import httpx
from dotenv import load_dotenv
from sqlalchemy import select

from .db import Vault, Write, connect
from .main import create_app
from .tms import TMS
from .workflow import today


async def main():
    load_dotenv()
    key = os.environ["SMOKE_TMS_KEY"]
    engine, db = connect(os.environ["DATABASE_URL"])
    vault = Vault(os.environ["CREDENTIAL_KEY"])
    try:
        async with httpx.AsyncClient() as upstream:
            tms = await TMS.register(db, vault, upstream, key)
            # Use a fresh test event only. Never take an existing shipment from the feed.
            from .db import uid

            row = await tms.request(
                "sandbox/ndr",
                key=uid(),
                body={
                    "reason_code": "CUSTOMER_NOT_REACHABLE",
                    "language": "en",
                    "customer_name": "Synthetic Demo",
                },
            )
            app = create_app(db=db, vault=vault, http=upstream, enabled=True)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as api:
                path = "/api/eval/conversations"
                start = await api.post(path, json={"awb": row["awb"], "tms_api_key": key})
                if start.status_code != 200 or not start.json().get("messages"):
                    raise RuntimeError("No opening")
                cid = start.json()["conversation_id"]
                date = today() + timedelta(days=1)
                if date.weekday() == 6:
                    date += timedelta(days=1)
                for message in (f"{date} morning", f"{date} afternoon", "yes", "yes"):
                    result = await api.post(f"{path}/{cid}/messages", json={"text": message})
                    if result.status_code != 200:
                        raise RuntimeError("Turn failed")
            shipment = await tms.shipment(row["awb"])
            events = [entry["event"] for entry in shipment["timeline"]]
            async with db() as session:
                writes = (await session.scalars(select(Write).where(Write.case == cid))).all()
            print("Re-attempt events", events.count("REATTEMPT_SCHEDULED"))
            print("Local writes", [(w.state, w.tries, w.evidence) for w in writes])
            if (
                len(writes) != 1
                or writes[0].state != "confirmed"
                or events.count("REATTEMPT_SCHEDULED") != 1
                or shipment.get("next_attempt") != {"date": date.isoformat(), "slot": "afternoon"}
            ):
                raise RuntimeError(
                    "Result pending or unexpected. Check the timeline before retrying."
                )
            print("PASS. The corrected slot was scheduled once.")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    try:
        asyncio.run(main())
    except Exception as exc:  # noqa: BLE001 - keep addresses, API keys and URLs off screen
        print("Smoke run did not complete.", type(exc).__name__)
        sys.exit(1)
