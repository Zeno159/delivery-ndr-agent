from uuid import uuid4

import pytest
from sqlalchemy import select

from app import extract
from app.db import Shipment, Write

API = "/api/desk"
HEAD = {"X-Desk": "1"}


async def open_desk(api, token=None):
    api.headers.update(HEAD)
    assert (await api.post(API + "/session", json={"token": token})).status_code == 200
    result = await api.get(API)
    assert result.status_code == 200, result.text
    return result.json()


def url(desk, awb="DL-1047"):
    return API + "/cases/" + next(row["id"] for row in desk["cases"] if row["awb"] == awb)


async def edit(api, path, text=None, action=None, **data):
    if "version" not in data:
        data["version"] = (await api.get(path)).json()["version"]
    if action:
        return await api.post(path + "/control", json={"action": action, **data})
    data.setdefault("client_id", str(uuid4()))
    return await api.post(path + "/messages", json={"text": text, **data})


async def test_demo_correction_duplicate_and_rescue(lab):
    api = lab.api
    desk = await open_desk(api)
    assert desk["metrics"]["rescued"] == 4
    path = url(desk)
    old = (await api.get(path)).json()
    assert old["state"] == "awaiting"
    assert (await edit(api, path, "afternoon")).status_code == 200
    assert (await edit(api, path, "yes", version=old["version"])).status_code == 409
    detail = (await api.get(path)).json()
    assert "afternoon" in detail["messages"][-1]["text"]
    mid = str(uuid4())
    for _ in range(2):
        assert (
            await edit(api, path, "yes", version=detail["version"], client_id=mid)
        ).status_code == 200
    assert (await api.get(API)).json()["metrics"]["rescued"] == 5
    async with lab.db() as s:
        ship = await s.scalar(select(Shipment).where(Shipment.awb == "DL-1047"))
        obj = lab.vault.open(ship.demo_state)
        assert obj["next_attempt"]["slot"] == "afternoon" and len(obj["timeline"]) == 2
        assert len((await s.scalars(select(Write).where(Write.case == old["id"]))).all()) == 1


async def test_desk_isolation_and_security(lab):
    api = lab.api
    assert (await api.get(API)).status_code == 403
    assert (await api.get(API, headers=HEAD)).status_code == 401
    path = url(await open_desk(api))
    assert (await api.post(API + "/open", json={"awb": "TEST001"})).status_code == 403
    api.cookies.clear()
    await open_desk(api)
    assert (await api.get(path)).status_code == 404
    assert (
        await api.post(path + "/control", json={"action": "claim", "version": ""})
    ).status_code == 404
    assert (await api.post(API + "/session", json={"token": "guess"})).status_code == 403


async def test_takeover_release_stop_paused(lab):
    api = lab.api
    path = url(await open_desk(api))
    initial = (await api.get(path)).json()
    assert (await edit(api, path, action="claim")).is_success
    assert (await edit(api, path, "yes", version=initial["version"])).status_code == 409
    assert (await edit(api, path, "yes")).is_success
    assert (await api.get(path)).json()["messages"][-1]["role"] == "customer"
    assert (await edit(api, path, action="send", template="refund")).status_code == 422
    assert (await edit(api, path, action="send", template="menu")).is_success
    assert (await edit(api, path, action="release")).is_success
    assert (await api.get(path)).json()["state"] == "collecting"
    assert (await api.post(API + "/pause", json={"paused": True})).is_success
    assert (await edit(api, path, "prepaid")).is_success
    assert (await api.get(path)).json()["state"] == "review"
    assert (await edit(api, path, action="claim")).is_success
    assert (await edit(api, path, action="send")).status_code == 409
    assert (await edit(api, path, "STOP", version="old")).is_success
    assert (await api.get(path)).json()["blocked"]
    assert (await api.post(API + "/pause", json={"paused": False})).is_success
    assert (await edit(api, path, action="release")).status_code == 409
    assert (await api.get(API)).json()["metrics"]["rescued"] == 4


@pytest.mark.parametrize("action", ["return", "prepaid"])
async def test_sandbox_desk(lab, monkeypatch, action):
    monkeypatch.setenv("OPS_ACCESS_TOKEN", "k" * 40)
    monkeypatch.setenv("POLL_TMS_KEY", "synthetic-test-secret")
    api = lab.api
    assert not (await open_desk(api, "k" * 40))["demo"]
    opened = await api.post(API + "/open", json={"awb": "TEST001"})
    path = API + "/cases/" + opened.json()["id"]
    assert (await edit(api, path, action)).is_success
    assert (await edit(api, path, "yes")).is_success
    detail = (await api.get(path)).json()
    assert detail["state"] == "confirmed"
    assert (await api.get(API)).json()["metrics"]["rescued"] == int(action == "prepaid")
    monkeypatch.delenv("OPS_ACCESS_TOKEN")
    assert (await api.get(API)).status_code == 401


async def test_demo_no_providers(lab, monkeypatch):
    async def fail(*args):
        pytest.fail("external call")

    monkeypatch.setattr(extract, "call", fail)
    monkeypatch.setattr(lab.http, "request", fail)
    monkeypatch.setenv("MODEL_ENABLED", "true")
    api = lab.api
    path = url(await open_desk(api), "DL-1172")
    assert (await edit(api, path, "other")).is_success
    assert (await edit(api, path, "prepaid")).is_success
    assert (await edit(api, path, "yes")).is_success
    assert (await api.get(path)).json()["state"] == "confirmed"


async def test_ownership_race_and_transfer(lab, monkeypatch):
    api = lab.api
    monkeypatch.setenv("POLL_TMS_KEY", "synthetic-test-secret")
    monkeypatch.setenv("OPS_ACCESS_TOKEN", "k" * 40)
    await open_desk(api, "k" * 40)
    opened = await api.post(API + "/open", json={"awb": "TEST001"})
    path = API + "/cases/" + opened.json()["id"]
    stale = (await api.get(path)).json()["version"]
    assert (await edit(api, path, action="claim")).is_success
    api.cookies.clear()
    await open_desk(api, "k" * 40)
    assert (await edit(api, path, action="claim", version=stale)).status_code == 409
    assert (await edit(api, path, action="release")).status_code == 403
    assert (await edit(api, path, action="transfer")).is_success
    assert (await edit(api, path, action="handoff")).is_success
    assert (await api.get(path)).json()["state"] == "review"
    assert (await edit(api, path, action="claim")).is_success
    assert (await edit(api, path, action="close", reason="disputed")).is_success
    detail = (await api.get(path)).json()
    assert detail["state"] == "closed" and detail["events"][-2]["step"] == "closure_disputed"


async def test_verified_booking_cannot_be_reset(lab):
    api = lab.api
    path = url(await open_desk(api), "DL-1014")
    assert (await edit(api, path, action="claim")).is_success
    assert (await edit(api, path, action="release")).status_code == 409
    assert (await edit(api, path, action="handoff")).is_success
    assert (await api.get(path)).json()["state"] == "confirmed"


async def test_expire_only_old_practice_data(lab):
    from datetime import timedelta

    from sqlalchemy import update

    from app.db import Tenant
    from app.demo import expire

    api = lab.api
    await open_desk(api)
    async with lab.db.begin() as s:
        await s.execute(
            update(Shipment).values(eligible_at=Shipment.eligible_at - timedelta(days=2))
        )
    api.cookies.clear()
    await open_desk(api)
    await expire(lab.db)
    async with lab.db() as s:
        assert len((await s.scalars(select(Tenant))).all()) == 2
        assert await s.get(Tenant, lab.tms.tenant)


async def test_desk_cannot_see_another_tenant_even_if_case_known(lab):
    from app.workflow import start

    cid, _ = await start(lab.tms, "TEST001")
    api = lab.api
    await open_desk(api)
    assert (await api.get(API + "/cases/" + cid)).status_code == 404
    assert (await edit(api, API + "/cases/" + cid, "STOP", version="stale")).status_code == 404


async def test_late_practice_replies_and_handoff(lab):
    from datetime import UTC, datetime, timedelta

    from app.chat import timers

    api = lab.api
    desk = await open_desk(api)
    await timers(lab.db, lab.vault, lab.http, datetime.now(UTC) + timedelta(minutes=16))
    for awb, value, expected in [
        ("DL-1172", "switch language to tamil", "collecting"),
        ("DL-1185", "prepaid", "awaiting"),
        ("DL-1159", "return", "awaiting"),
    ]:
        path = url(desk, awb)
        before = (await api.get(path)).json()
        assert "Dellivery" in before["messages"][0]["text"]
        assert before["timedOut"]
        assert (await edit(api, path, value)).is_success
        detail = (await api.get(path)).json()
        assert detail["state"] == expected
        assert detail["messages"][-1]["role"] == "agent"
        if awb == "DL-1172":
            assert detail["language"] == "ta"
            assert (await edit(api, path, "english")).is_success
            assert (await api.get(path)).json()["language"] == "en"
            assert (await edit(api, path, "operator")).is_success
            assert "support team" in (await api.get(path)).json()["messages"][-1]["text"]
    path = url(desk, "DL-1102")
    initial = (await api.get(path)).json()
    assert "Support" in initial["messages"][-1]["text"]
    assert (await edit(api, path, action="claim")).is_success
    detail = (await api.get(path)).json()
    assert detail["alias"] in detail["messages"][-1]["text"]
    assert "Dellivery support" in detail["messages"][-1]["text"]


async def test_rating_and_silent_restart(lab):
    from datetime import UTC, datetime, timedelta

    from app.feedback import process

    api = lab.api
    path = url(await open_desk(api), "DL-1185")
    for text in ("prepaid", "yes", "no"):
        assert (await edit(api, path, text)).is_success
    detail = (await api.get(path)).json()
    assert "anything else" in detail["messages"][-3]["text"]
    assert detail["question"] == "thanks"
    data = {"stars": 2, "comment": "The button was slow"}
    assert (await api.post(path + "/feedback", json=data)).status_code == 201
    assert (await api.post(path + "/feedback", json=data)).status_code == 409
    assert await process(lab.db, lab.vault) == 0
    when = datetime.now(UTC) + timedelta(minutes=3)
    assert await process(lab.db, lab.vault, when) == 1
    assert await process(lab.db, lab.vault, when) == 0
    rating = (await api.get(path)).json()["feedback"]
    assert rating == {"stars": 2, "issue": "slow", "sentiment": "negative", "source": "local"}
    overview = await api.get(API)
    assert data["comment"] not in overview.text
    assert any(r["feedback"] == rating for r in overview.json()["cases"])
    assert (await edit(api, path, "STOP")).is_success
    before = (await api.get(path)).json()["messages"]
    for _ in range(2):
        assert (await api.post(path + "/restart")).status_code == 202
    detail = (await api.get(path)).json()
    assert detail["messages"] == before and detail["blocked"] and detail["restart"]
    assert sum(a["step"] == "reconsent_requested" for a in detail["events"]) == 1


async def test_batch_redaction_and_courier_projection(lab, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from app import feedback

    for name, value in {
        "OPS_ACCESS_TOKEN": "k" * 40,
        "POLL_TMS_KEY": "synthetic-test-secret",
        "FEEDBACK_BATCH_LLM": "true",
        "MODEL_ENABLED": "true",
        "GROQ_API_KEY": "test",
    }.items():
        monkeypatch.setenv(name, value)
    calls = []

    async def fake(items):
        calls.append(items)
        return [feedback.local(**item) for item in items]

    monkeypatch.setattr(feedback, "groq_batch", fake)
    api = lab.api
    await open_desk(api, "k" * 40)
    lab.remote.ship["timeline"][0]["note"] = "Private courier note"
    for i in range(2):
        awb = lab.remote.row["awb"] = lab.remote.ship["awb"] = f"TEST00{i}"
        lab.remote.row["ndr_id"] = f"n{i}"
        opened = await api.post(API + "/open", json={"awb": awb})
        path = API + "/cases/" + opened.json()["id"]
        delivery = await api.get(path + "/delivery")
        assert delivery.json()["events"] == [{"event": "DELIVERY_FAILED", "at": None}]
        assert "Private" not in delivery.text
        assert (await edit(api, path, "status")).is_success
        assert "unsuccessful" in (await api.get(path)).json()["messages"][-1]["text"]
        assert (await edit(api, path, "human")).is_success
        data = {"stars": 1, "comment": "Slow for 9990000001"}
        assert (await api.post(path + "/feedback", json=data)).status_code == 201
    assert not calls
    assert await feedback.process(lab.db, lab.vault, datetime.now(UTC) + timedelta(minutes=3)) == 2
    assert calls == [[{"index": i, "stars": 1, "cues": ["slow"]} for i in range(2)]]


async def test_browser_status_pages(lab):
    api = lab.api
    assert "server-timing" in (await api.get("/health/live")).headers
    old = await api.get("/index.html", follow_redirects=False)
    assert old.status_code == 308 and old.headers["location"] == "/"
    browser = {"accept": "text/html"}
    missing = await api.get("/missing", headers=browser)
    assert missing.status_code == 404 and "Page not found" in missing.text
    assert (await api.get("/api/missing", headers=browser)).json()["detail"]


async def test_operator_route_and_synthetic_masked_model_turn(lab, monkeypatch):
    import json

    monkeypatch.setenv("OPS_ACCESS_TOKEN", "k" * 40)
    monkeypatch.setenv("POLL_TMS_KEY", "synthetic-test-secret")
    monkeypatch.setenv("MODEL_ENABLED", "true")
    monkeypatch.setenv("GROQ_API_KEY", "test")
    monkeypatch.setattr(extract, "cooldown", {})
    invoked = []

    async def synthetic(provider, payload):
        assert json.loads(payload)["latest"] == "i prefer cashless delivery"
        invoked.append(provider)
        return extract.Extraction(
            language="en", intent="prepaid", ambiguous=False, slot=None, offset=None
        )

    monkeypatch.setattr(extract, "call", synthetic)
    api = lab.api
    await open_desk(api, "k" * 40)
    opened = await api.post(API + "/open", json={"awb": "TEST001"})
    path = API + "/cases/" + opened.json()["id"]
    assert (await edit(api, path, "I prefer cashless delivery")).is_success
    detail = (await api.get(path)).json()
    assert detail["messages"][0]["text"].startswith("Hi, I’m Tara")
    assert "\n\nWe missed you" in detail["messages"][0]["text"]
    assert detail["messages"][-1]["route"] == "small"
    assert detail["question"] == "COD_NOT_READY"
    assert (await edit(api, path, "prepaid")).is_success
    assert (await api.get(path)).json()["messages"][-1]["route"] == "local"
    assert invoked == ["small"] and not lab.remote.effects


@pytest.mark.parametrize("when", ["during", "after", "uncertain", "stop"])
async def test_delayed_receipt_address_handoff(lab, monkeypatch, when, capsys):
    from datetime import date

    from sqlalchemy import text

    from app import workflow
    from app.trace import inspect

    monkeypatch.setenv("OPS_ACCESS_TOKEN", "k" * 40)
    monkeypatch.setenv("POLL_TMS_KEY", "synthetic-test-secret")
    monkeypatch.setattr(workflow, "today", lambda: date(2026, 12, 26))
    lab.remote.row["reason_code"] = "CUSTOMER_REFUSED"
    lab.remote.row["customer"]["preferred_language"] = "hi"
    api = lab.api
    await open_desk(api, "k" * 40)
    opened = await api.post(API + "/open", json={"awb": "TEST001"})
    path = API + "/cases/" + opened.json()["id"]
    assert (await edit(api, path, "English")).is_success
    assert (await edit(api, path, "yes please deliver on monday 28 evevning")).is_success
    detail = (await api.get(path)).json()
    assert "2026-12-28, evening" in detail["messages"][-1]["text"]
    assert detail["state"] == "awaiting" and not lab.remote.effects
    lab.remote.mode = "fail"
    assert (await edit(api, path, "yes")).is_success
    assert (await api.get(path)).json()["state"] == "pending"
    if when == "during":
        assert (await edit(api, path, "can I also change the address")).is_success
    lab.remote.mode = "ok"
    if when == "stop":
        assert (await edit(api, path, "STOP")).is_success
    if when == "uncertain":
        lab.remote.ship["timeline"].append({"event": "OTHER"})
    async with lab.db.begin() as s:
        await s.execute(text("UPDATE outbox SET due = now()"))
    await lab.worker.run()
    assert await lab.worker.run() is None
    detail = (await api.get(path)).json()
    replies = [r["text"] for r in detail["messages"] if r["role"] == "agent"]
    if when == "stop":
        assert detail["blocked"] and "checking" in replies[-1]
        return
    if when == "uncertain":
        assert "couldn’t verify" in replies[-1] and not lab.remote.effects
    else:
        assert sum("scheduled for 2026-12-28, evening" in r for r in replies) == 1
        assert len(lab.remote.effects) == 1
    if when != "during":
        assert (await edit(api, path, "can I also change the address")).is_success
    detail = (await api.get(path)).json()
    assert detail["state"] == "review" and detail["question"] == "address_review"
    assert any("address hasn’t been changed" in m["text"] for m in detail["messages"])
    assert (await edit(api, path, action="claim")).is_success
    assert (await edit(api, path, action="send", template="ADDRESS_ISSUE")).is_success
    assert (await edit(api, path, action="release")).status_code == 409
    assert not lab.remote.ship["address"]
    await inspect(lab.db, lab.tms.tenant, "TEST001")
    out = capsys.readouterr().out
    assert "address_review_requested" in out and "write revision" in out
    assert "TEST001" not in out and "evevning" not in out
    await inspect(lab.db, "other-tenant", "TEST001")
    assert "No local case" in capsys.readouterr().out


async def test_browser_early_ack_then_background_receipt(lab, monkeypatch):
    from fastapi import BackgroundTasks

    pending = []
    monkeypatch.setenv("POLL_TMS_KEY", "synthetic-test-secret")
    monkeypatch.setenv("OPS_ACCESS_TOKEN", "k" * 40)
    monkeypatch.setattr(
        BackgroundTasks, "add_task", lambda self, fn, key: pending.append((fn, key))
    )
    api = lab.api
    await open_desk(api, "k" * 40)
    path = API + "/cases/" + (await api.post(API + "/open", json={"awb": "TEST001"})).json()["id"]
    assert (await edit(api, path, "tomorrow evening")).is_success
    assert (await edit(api, path, "yes", acknowledge_early=True)).is_success
    detail = (await api.get(path)).json()
    assert detail["state"] == "pending" and "checking" in detail["messages"][-1]["text"]
    assert not lab.remote.effects and len(pending) == 1
    fn, key = pending[0]
    # A scheduled worker can win the lease before the HTTP wake.
    assert await lab.worker.run() == "confirmed"
    assert await fn(key) == "confirmed"
    detail = (await api.get(path)).json()
    assert detail["state"] == "confirmed" and len(lab.remote.effects) == 1
    assert sum("scheduled for" in m["text"] for m in detail["messages"]) == 1
