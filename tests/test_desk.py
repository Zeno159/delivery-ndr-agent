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
