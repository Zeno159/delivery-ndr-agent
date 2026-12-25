import json
import os
from datetime import date
from types import SimpleNamespace

import httpx
import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from dotenv import load_dotenv
from sqlalchemy import text
from sqlalchemy.engine import make_url

from app import workflow
from app.db import Vault, connect
from app.main import create_app
from app.outbox import EVENTS, Dispatcher
from app.tms import TMS


class ProcessDeath(Exception):
    """Test process ends after remote commit, before the handler can save a receipt."""


class Fake:
    def __init__(self):
        self.row = {
            "awb": "TEST001",
            "ndr_id": "n1",
            "brand": "Demo",
            "status": "open",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "attempt_no": 1,
            "attempted_at": "2026-12-24T06:30:00Z",
            "customer": {"phone": "9990000001"},
        }
        self.ship = {
            "awb": "TEST001",
            "status": "NDR",
            "opted_out": False,
            "payment_mode": "COD",
            "address": {},
            "next_attempt": None,
            "timeline": [{"event": "DELIVERY_FAILED"}],
        }
        self.calls = []
        self.effects = []
        self.mode = "ok"
        self.serviceable = True
        self.errors = []

    def respond(self, r):
        path = r.url.path
        self.calls.append(r)
        if self.errors:
            return httpx.Response(self.errors.pop(0), headers={"Retry-After": "21"})
        if path == "/v1/ndr":
            n = int(r.url.params.get("page", "1"))
            nxt = 2 if "page" in r.url.params and n == 1 else None
            return httpx.Response(200, json={"data": [self.row], "next_page": nxt, "page": n})
        if "/pincodes/" in path:
            return httpx.Response(
                200, json={"pincode": path.split("/")[-1], "serviceable": self.serviceable}
            )
        if r.method == "GET":
            return httpx.Response(200, json=self.ship)
        key = r.headers["Idempotency-Key"]
        if self.mode == "fail":
            return httpx.Response(500)
        if self.mode == "reject":
            return httpx.Response(422)
        action = path.split("/")[-1]
        body = json.loads(r.content)
        # Deliberately provide no server-side deduplication in the fake.
        self.effects.append(key)
        self.ship["timeline"].append({"event": EVENTS[action]})
        if action == "reattempt":
            self.ship.update(
                status="REATTEMPT_SCHEDULED", next_attempt={k: body[k] for k in ("date", "slot")}
            )
        elif action == "payment-mode":
            self.ship["payment_mode"] = "PREPAID_PENDING"
        elif action == "address":
            self.ship["address"] = body
        elif action == "rto":
            self.ship["status"] = "RTO_CONFIRMED"
        else:
            self.ship["opted_out"] = True
        if self.mode == "crash":
            raise ProcessDeath()
        if self.mode == "lost":
            raise httpx.ReadTimeout("lost", request=r)
        if self.mode == "ambiguous":
            self.ship["timeline"].append({"event": "ANOTHER_ACTION"})
            return httpx.Response(500)
        return httpx.Response(200, json=self.ship)


@pytest.fixture(scope="session")
def test_url():
    load_dotenv()
    url = os.getenv("TEST_DATABASE_URL", "")
    if (
        not url
        or make_url(url).database != "ndr_test"
        or make_url(url).host not in ("localhost", "127.0.0.1")
    ):
        pytest.fail("Provide a dedicated local TEST_DATABASE_URL ending in /ndr_test")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("MIGRATION_DATABASE_URL", url)
        command.upgrade(Config("alembic.ini"), "head")
    return url


@pytest.fixture
async def lab(test_url, monkeypatch):
    monkeypatch.setattr(workflow, "today", lambda: date(2026, 12, 24))
    engine, db = connect(test_url)
    async with db.begin() as s:
        await s.execute(text("TRUNCATE tenants CASCADE"))
    vault = Vault(Fernet.generate_key())
    fake = Fake()
    async with httpx.AsyncClient(transport=httpx.MockTransport(fake.respond)) as http:
        client = await TMS.register(db, vault, http, "synthetic-test-secret")
        app = create_app(db=db, vault=vault, http=http, enabled=True)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as api:
            yield SimpleNamespace(
                db=db,
                vault=vault,
                remote=fake,
                http=http,
                api=api,
                tms=client,
                worker=Dispatcher(db, vault, http),
                engine=engine,
                url=test_url,
            )
    await engine.dispose()
