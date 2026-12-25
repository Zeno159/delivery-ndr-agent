import asyncio

import httpx
import pytest
from conftest import ProcessDeath
from sqlalchemy import func, select, text

from app.db import Audit, Case, Tenant, Write, connect
from app.main import create_app
from app.outbox import Dispatcher
from app.tms import TMS, Unavailable
from app.workflow import Conflict, enqueue, poll_page, propose, start, validate

BASE = "/api/eval/conversations"
SLOT = {"date": "2026-12-25", "slot": "morning", "note": "Customer confirmed"}
ADDRESS = {"line1": "25 Test Street", "city": "Demo", "landmark": "Library", "pincode": "110001"}


async def intent(lab, action="reattempt", body=SLOT):
    cid, _ = await start(lab.tms, "TEST001")
    if action == "opt-out":
        return await enqueue(lab.db, lab.vault, cid, stop=True)
    rev = await propose(lab.db, lab.vault, cid, action, body, 0)
    return await enqueue(lab.db, lab.vault, cid, rev)


async def begin(lab):
    r = await lab.api.post(BASE, json={"awb": "TEST001", "tms_api_key": "synthetic-test-secret"})
    assert r.status_code == 200, r.text
    assert set(r.json()) == {"conversation_id", "messages"}
    return BASE + "/" + r.json()["conversation_id"] + "/messages"


async def reply(lab, path, value):
    r = await lab.api.post(path, json={"text": value})
    assert r.status_code == 200, r.text
    return r.json()["messages"]


@pytest.mark.parametrize(
    "action,body",
    [
        ("reattempt", SLOT),
        ("address", ADDRESS),
        ("payment-mode", {"mode": "prepaid"}),
        ("rto", {"reason": "Customer confirmed return"}),
        ("opt-out", {}),
    ],
)
async def test_lost_success(lab, action, body):
    key = await intent(lab, action, body)
    lab.remote.mode = "lost"
    assert await lab.worker.run(key) == "confirmed"
    assert await lab.worker.run(key) == "confirmed"
    assert lab.remote.effects == [key]
    assert lab.remote.calls[-1].method == "GET"
    async with lab.db() as s:
        row = await s.get(Write, key)
        assert row.tries == 1 and row.evidence == "reconciled"
        assert b"Test Street" not in row.body


async def test_crash_restart_with_new_pool(lab):
    key = await intent(lab)
    lab.remote.mode = "crash"
    with pytest.raises(ProcessDeath):
        await lab.worker.run(key)
    await lab.engine.dispose()
    engine, db = connect(lab.url)
    async with db.begin() as s:
        assert (await s.get(Write, key)).state == "sent"
        await s.execute(text("UPDATE outbox SET expires = now() - interval '1 minute'"))
    assert await Dispatcher(db, lab.vault, lab.http).run() == "confirmed"
    assert lab.remote.effects == [key]
    assert lab.remote.calls[-1].method == "GET"
    await engine.dispose()


async def test_retry_reads_and_same_body(lab):
    key = await intent(lab)
    lab.remote.mode = "fail"
    assert await lab.worker.run(key) == "sent"
    async with lab.db.begin() as s:
        await s.execute(text("UPDATE outbox SET due=now()"))
    lab.remote.mode = "ok"
    assert await lab.worker.run(key) == "confirmed"
    posts = [r for r in lab.remote.calls if r.method == "POST"]
    assert len(posts) == 2 and posts[0].content == posts[1].content
    assert all(r.headers["Idempotency-Key"] == key for r in posts)
    assert lab.remote.calls[-3].url.path.endswith("/shipments/TEST001")


async def test_racing_confirmations_and_workers(lab):
    cid, _ = await start(lab.tms, "TEST001")
    rev = await propose(lab.db, lab.vault, cid, "reattempt", SLOT, 0)
    keys = await asyncio.gather(*(enqueue(lab.db, lab.vault, cid, rev) for _ in range(5)))
    assert len(set(keys)) == 1
    await asyncio.gather(*(lab.worker.run(k) for k in keys))
    assert lab.remote.effects == [keys[0]]


async def test_exact_hooks_and_correction(lab):
    path = await begin(lab)
    assert await begin(lab) == path
    await reply(lab, path, "yes")
    await reply(lab, path, "tomorrow morning")
    await reply(lab, path, "yes, but afternoon")
    await reply(lab, path, "yes")
    assert not lab.remote.effects
    await reply(lab, path, "tomorrow afternoon")
    assert not lab.remote.effects
    lab.remote.mode = "lost"
    assert "scheduled" in (await reply(lab, path, "yes"))[0]["text"]
    await reply(lab, path, "yes")
    assert len(lab.remote.effects) == 1 and lab.remote.ship["next_attempt"]["slot"] == "afternoon"
    async with lab.db() as s:
        assert (
            await s.scalar(
                select(func.count()).select_from(Audit).where(Audit.step == "opening_posted")
            )
        ) == 1


async def test_stop_before_pending_dispatch(lab):
    path = await begin(lab)
    key = await intent(lab)
    assert await reply(lab, path, "STOP") == []
    assert await reply(lab, path, "yes") == []
    assert await reply(lab, path, "STOP") == []
    assert await lab.worker.run(key) == "cancelled"
    assert lab.remote.ship["opted_out"] and len(lab.remote.effects) == 1


async def test_unserviceable(lab):
    lab.remote.serviceable = False
    assert await lab.worker.run(await intent(lab, "address", ADDRESS)) == "rejected"
    assert not lab.remote.effects


@pytest.mark.parametrize("mode,result", [("ambiguous", "review"), ("reject", "rejected")])
async def test_no_retry_on_conflict(lab, mode, result):
    key = await intent(lab)
    lab.remote.mode = mode
    assert await lab.worker.run(key) == result
    assert await lab.worker.run(key) == result
    assert len([r for r in lab.remote.calls if r.method == "POST"]) == 1


@pytest.mark.parametrize("change", ["status", "event", "owner"])
async def test_stale(lab, change):
    key = await intent(lab)
    if change == "status":
        lab.remote.ship["status"] = "RTO_CONFIRMED"
    if change == "event":
        lab.remote.row["ndr_id"] = "n2"
    if change == "owner":
        async with lab.db.begin() as s:
            await s.execute(text("UPDATE ndr_cases SET owner='desk'"))
    assert await lab.worker.run(key) in ("review", "cancelled")
    assert not lab.remote.effects


async def test_paging_and_500(lab):
    lab.remote.errors = [500]
    assert await poll_page(lab.tms) == 2
    assert await poll_page(lab.tms) is None
    async with lab.db() as s:
        assert (await s.get(Tenant, lab.tms.tenant)).page == 1
        assert await s.scalar(select(func.count()).select_from(Case)) == 1


async def test_shared_limit_and_reserve(lab):
    for _ in range(10):
        await lab.tms.reserve(True)
    with pytest.raises(Unavailable):
        await lab.tms.reserve(True)
    await asyncio.gather(*(lab.tms.reserve(False) for _ in range(20)))
    with pytest.raises(Unavailable):
        await lab.tms.reserve(False)
    other = await TMS.register(lab.db, lab.vault, lab.http, "other-tenant")
    assert await other.reserve(False) == "other-tenant"


async def test_429_cooldown(lab):
    lab.remote.errors = [429]
    with pytest.raises(Unavailable) as e:
        await lab.tms.shipment("TEST001")
    assert e.value.delay == 21
    with pytest.raises(Unavailable):
        await lab.tms.shipment("TEST001")
    assert len(lab.remote.calls) == 1


async def test_credentials_and_toggle(lab):
    r = await lab.api.post(BASE, json={"awb": "TEST001", "tms_api_key": "private token"})
    assert r.status_code == 422 and "private" not in r.text
    app = create_app(enabled=False)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as a:
        assert (await a.post(BASE, json={})).status_code == 404
    assert (await lab.api.post("/internal/jobs/run-due")).status_code == 403


@pytest.mark.parametrize("day", ["2026-12-23", "2026-12-27", "2026-12-28"])
async def test_date_window(lab, day):
    with pytest.raises(Conflict):
        validate("reattempt", dict(SLOT, date=day))


async def test_per_key_circuit(lab):
    lab.remote.errors = [500] * 5
    for _ in range(5):
        with pytest.raises(Unavailable):
            await lab.tms.request("shipments/TEST001")
    with pytest.raises(Unavailable):
        await lab.tms.request("shipments/TEST001")
    assert len(lab.remote.calls) == 5
    async with lab.db.begin() as s:
        await s.execute(text("UPDATE tenants SET probe_after=now()-interval '1 second'"))
    assert (await lab.tms.shipment("TEST001"))["status"] == "NDR"
    async with lab.db() as s:
        assert (await s.get(Tenant, lab.tms.tenant)).transient_errors == 0


async def test_scheduler_and_restart_pending(lab, monkeypatch):
    monkeypatch.setenv("JOB_SECRET", "testjob")
    monkeypatch.delenv("POLL_TMS_KEY", raising=False)
    key = await intent(lab)
    result = await lab.api.post(
        "/internal/jobs/run-due", headers={"Authorization": "Bearer testjob"}
    )
    assert result.json()["processed"] == 1
    assert lab.remote.effects == [key]


async def test_invalid_correction_clears_old_yes(lab):
    path = await begin(lab)
    await reply(lab, path, "tomorrow morning")
    await reply(lab, path, "2026-12-27 afternoon")
    await reply(lab, path, "yes")
    assert not lab.remote.effects


async def test_quota_does_not_consume_dispatch(lab):
    key = await intent(lab)
    for _ in range(26):
        await lab.tms.reserve(False)
    assert await lab.worker.run(key) == "pending"
    async with lab.db() as s:
        assert (await s.get(Write, key)).tries == 0
    assert not lab.remote.effects


async def test_cross_tenant_suppression(lab):
    path = await begin(lab)
    await reply(lab, path, "STOP")
    lab.remote.ship["opted_out"] = False
    lab.remote.ship["awb"] = lab.remote.row["awb"] = "TEST002"
    lab.remote.row.update(ndr_id="n2", brand="Second")
    _, messages = await start(lab.tms, "TEST002")
    assert not messages
    other = await TMS.register(lab.db, lab.vault, lab.http, "separate-test-tenant")
    _, messages = await start(other, "TEST002")
    assert (
        messages and lab.remote.calls[-1].headers["authorization"] == "Bearer separate-test-tenant"
    )


async def test_missing_state_cannot_authorize_retry(lab):
    key = await intent(lab)
    lab.remote.ship.pop("next_attempt")
    assert await lab.worker.run(key) == "review"
    assert not lab.remote.effects


async def test_batched_page_replay_and_atomic_recipient_check(lab, monkeypatch):
    from sqlalchemy import event

    from app.db import Shipment

    rows = [dict(lab.remote.row, awb=f"T{i}", ndr_id=f"n{i}") for i in range(50)]
    rows[1]["awb"] = rows[0]["awb"]
    rows[-1] = rows[-2]
    rows[3]["attempt_no"] = 5

    async def page(_page):
        return rows, None

    monkeypatch.setattr(lab.tms, "page", page)
    commands = []

    @event.listens_for(lab.engine.sync_engine, "before_cursor_execute")
    def capture(conn, cursor, statement, parameters, context, many):
        commands.append(statement.split()[0])

    await poll_page(lab.tms)
    assert len(commands) <= 10, commands
    await poll_page(lab.tms)
    rows.append(dict(rows[0], awb="ROLLBACK"))
    rows[2] = dict(rows[2], customer={"phone": "9990000002"})
    with pytest.raises(Conflict):
        await poll_page(lab.tms)
    async with lab.db() as s:
        assert await s.scalar(select(func.count()).select_from(Shipment)) == 48
        assert await s.scalar(select(func.count()).select_from(Case)) == 49
        assert await s.scalar(select(func.count()).select_from(Audit)) == 49
        assert (
            await s.scalar(select(func.count()).select_from(Case).where(Case.state == "review"))
            == 1
        )
