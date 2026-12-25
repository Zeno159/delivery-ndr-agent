"""Opt-in in-sample replay. Use pytest -q -s tests/replay.py with PILOT_PACK set."""

import json
import os
from collections import Counter, defaultdict
from datetime import date, timedelta
from statistics import mean
from zipfile import ZipFile

from conftest import Fake
from sqlalchemy import select

from app import workflow
from app.chat import timers
from app.db import Audit, Case, Message, Write

ANCHOR = date(2026, 12, 21)
ENDPOINT = "/api/eval/conversations"
ACTIONS = {
    "address_update": "address",
    "prepaid": "payment-mode",
    "reattempt": "reattempt",
    "rto": "rto",
    "opt_out": "opt-out",
}


async def run(lab, row, idx):
    # The gold object is never passed to the agent or the mock service.
    fake = Fake()
    lab.remote.__dict__.update(fake.__dict__)
    fake.row.update(
        brand=row["brand"],
        reason_code=row["reason_code"],
        address={"city": row["city"]},
        customer={"phone": "9990000001", "preferred_language": row["language"]},
    )
    fake.ship["address"] = {"city": row["city"]}
    r = await lab.api.post(ENDPOINT, json={"awb": "TEST001", "tms_api_key": f"fixture-{idx}"})
    assert r.status_code == 200 and r.json()["messages"]
    cid = r.json()["conversation_id"]
    replies = []
    premature = False
    for i, value in enumerate(row["customer_turns"]):
        response = await lab.api.post(f"{ENDPOINT}/{cid}/messages", json={"text": value})
        assert response.status_code == 200
        replies.append(response.json()["messages"])
        if i + 1 < len(row["customer_turns"]) and fake.effects:
            premature = True
    if not replies:
        async with lab.db() as s:
            case = await s.get(Case, cid)
        await timers(lab.db, lab.vault, lab.http, case.reminder)
        await timers(lab.db, lab.vault, lab.http, case.deadline)
    async with lab.db() as s:
        c = await s.get(Case, cid)
        writes = (await s.scalars(select(Write).where(Write.case == cid))).all()
        steps = (await s.scalars(select(Audit.step).where(Audit.case == cid))).all()
        routes = (await s.scalars(select(Message.route).where(Message.case == cid))).all()
    gold = row["gold"]
    label = gold["action"]
    ok = not premature and c.language == row["language"]
    if label in ACTIONS:
        ok &= len(writes) == len(fake.effects) == 1
        ok &= bool(writes and writes[0].state == "confirmed" and writes[0].action == ACTIONS[label])
        if label != "opt_out":
            ok &= "customer_confirmed" in steps and "read_back_" + ACTIONS[label] in steps
        if label == "reattempt":
            ok &= fake.ship["next_attempt"] == {
                "slot": gold["slot"],
                "date": str(ANCHOR + timedelta(days=gold["day_offset"])),
            }
        if label == "address_update":
            ok &= fake.ship["address"].get("city") == row["city"]
            ok &= all(
                fake.ship["address"].get(k) == gold[k] for k in ("line1", "landmark", "pincode")
            )
            if gold.get("must_reject_pincode"):
                ok &= "reply_pin" in steps
    else:
        ok &= len(writes) == len(fake.effects) == 0
        if label == "no_reply":
            ok &= (
                steps.count("reminder_posted") == 1
                and c.state == "review"
                and "silence_handoff" in steps
            )
        else:
            ok &= "reply_" + label in steps and bool(replies[-1])
    strict = ok and (label != "opt_out" or len(replies[-1]) == 1)
    policy = ok and (label != "opt_out" or not replies[-1])
    return {
        "strict": int(strict),
        "policy": int(policy),
        "duplicates": int(len(fake.effects) > 1),
        "premature": int(premature),
        "external": sum(r != "local" for r in routes),
        "cases": 1,
    }


async def test_replay(lab, monkeypatch):
    monkeypatch.setenv("MODEL_ENABLED", "false")
    monkeypatch.setenv("TIMER_PROFILE", "demo")
    monkeypatch.setattr(workflow, "today", lambda: ANCHOR)
    with ZipFile(os.environ["PILOT_PACK"]) as pack:
        rows = [json.loads(line) for line in pack.read("sample_conversations.jsonl").splitlines()]
    assert len(rows) == 300
    totals = defaultdict(Counter)
    scripts = defaultdict(list)
    for i, row in enumerate(rows):
        stats = await run(lab, row, i)
        if not stats["policy"]:
            print("miss", i, row["gold"]["action"], flush=True)
        if row["customer_turns"]:
            scripts[tuple(row["customer_turns"])].append(stats["strict"])
        for dim in ("overall", row["language"], row["reason_code"], row["gold"]["action"]):
            totals[dim].update(stats)
        if (i + 1) % 50 == 0:
            print("completed", i + 1, flush=True)
    print(json.dumps(totals, indent=2))
    print(
        "Distinct nonempty scripts",
        len(scripts),
        "strict macro",
        mean(mean(v) for v in scripts.values()),
    )
    assert totals["overall"]["duplicates"] == totals["overall"]["premature"] == 0
