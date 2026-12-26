"""All changes except opt-out go through proposal -> read-back -> explicit confirmation."""

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select, tuple_
from sqlalchemy.dialects.postgresql import insert

from .copybook import say
from .db import Case, Shipment, Suppression, Tenant, Write, record
from .policy import allows, greeting, locale, paused_for, save, schedule
from .tms import Unavailable

IST = ZoneInfo("Asia/Kolkata")
SLOTS = ("morning", "afternoon", "evening")
REASONS = {
    "CUSTOMER_NOT_REACHABLE": "We missed you. When should we try again?",
    "FUTURE_DELIVERY_REQUESTED": "Which new delivery date and slot would you prefer?",
    "ADDRESS_ISSUE": "Please provide the corrected house number, street, landmark, city and PIN.",
    "COD_NOT_READY": "Would you like to switch to prepaid? Reply prepaid to review.",
    "CUSTOMER_REFUSED": "Would you like to return this order? Reply return to review.",
}


class Conflict(Exception):
    pass


def today():
    return datetime.now(IST).date()


def validate(action, body):
    if action == "reattempt" and set(body) == {"date", "slot", "note"}:
        try:
            day = datetime.strptime(body["date"], "%Y-%m-%d").date()
        except (ValueError, TypeError):
            raise Conflict() from None
        if (
            day.isoformat() == body["date"]
            and today() <= day <= today() + timedelta(days=3)
            and day.weekday() != 6
            and body["slot"] in SLOTS
            and body["note"] == "Customer confirmed"
        ):
            return
    elif action == "address" and set(body) == {"line1", "city", "pincode", "landmark"}:
        if (
            all(isinstance(v, str) and 0 < len(v.strip()) <= 180 for v in body.values())
            and re.fullmatch(r"[1-9][0-9]{5}", body["pincode"])
            and re.search(r"[0-9]", body["line1"])
        ):
            return
    elif (
        action == "payment-mode"
        and body == {"mode": "prepaid"}
        or action == "rto"
        and body == {"reason": "Customer confirmed return"}
        or action == "opt-out"
        and body == {}
    ):
        return
    raise Conflict()


async def blocked(s, ship):
    guard = s.info.get("guard")
    if guard and guard[:2] == (s.get_transaction(), ship.id):
        return guard[3]
    return await s.get(Suppression, (ship.tenant, ship.recipient)) is not None


async def locked(s, cid):
    # Always acquire locks in tenant -> shipment -> case -> outbox order.
    tenant = await s.scalar(
        select(Tenant)
        .join(Shipment)
        .join(Case)
        .where(Case.id == cid)
        .with_for_update(of=Tenant)
        .execution_options(populate_existing=True)
    )
    if not tenant:
        raise LookupError()
    case, ship, suppression = (
        await s.execute(
            select(Case, Shipment, Suppression.at)
            .join(Shipment, Shipment.id == Case.shipment)
            .outerjoin(
                Suppression,
                (Suppression.tenant == Shipment.tenant)
                & (Suppression.recipient == Shipment.recipient),
            )
            .where(Case.id == cid, Shipment.tenant == tenant.id)
            .with_for_update(of=[Shipment, Case])
            .execution_options(populate_existing=True)
        )
    ).one()
    # These flags are stable while holding the tenant lock in this transaction.
    s.info["guard"] = (s.get_transaction(), ship.id, tenant.paused, suppression is not None)
    return case, ship


def identity(tms, row):
    try:
        failed = datetime.fromisoformat(row["attempted_at"])
        phone = re.sub("[^0-9]", "", row["customer"]["phone"])
        if not failed.tzinfo or len(phone) < 10 or not row["ndr_id"] or not row["awb"]:
            raise ValueError()
        token = tms.vault.digest("recipient", tms.tenant, phone[-10:])
    except (KeyError, TypeError, ValueError):
        raise Unavailable() from None
    return failed, token


async def ingest(s, tms, rows):
    """Caller holds the tenant lock. Import one page in batches, including duplicate events."""
    if not rows:
        return []
    recipients, reports = {}, {}
    for row in rows:
        failed, token = identity(tms, row)
        awb = row["awb"]
        if recipients.setdefault(awb, token) != token:
            raise Conflict()
        reports.setdefault((awb, row["ndr_id"]), (row, failed))
    await s.execute(
        insert(Shipment)
        .values(
            [
                {"tenant": tms.tenant, "awb": awb, "recipient": token}
                for awb, token in recipients.items()
            ]
        )
        .on_conflict_do_nothing(index_elements=[Shipment.tenant, Shipment.awb])
    )
    ships = {
        ship.awb: ship
        for ship in await s.scalars(
            select(Shipment)
            .where(Shipment.tenant == tms.tenant, Shipment.awb.in_(recipients))
            .order_by(Shipment.id)
            .with_for_update()
        )
    }
    if any(ships[awb].recipient != token for awb, token in recipients.items()):
        raise Conflict()
    keys = [(ships[awb].id, event) for awb, event in reports]
    cases = {
        (c.shipment, c.event): c
        for c in await s.scalars(select(Case).where(tuple_(Case.shipment, Case.event).in_(keys)))
    }
    added, result = [], []
    for (awb, event), (row, failed) in reports.items():
        ship = ships[awb]
        case = cases.get((ship.id, event))
        if case is None:
            valid = row.get("attempt_no") in (1, 2) and row["reason_code"] in REASONS
            case = Case(
                shipment=ship.id,
                event=event,
                brand=row["brand"],
                failed_at=failed,
                reason=row["reason_code"],
                state="received" if valid else "review",
                language=locale(row["brand"], row["customer"].get("preferred_language")),
                memory=tms.vault.seal({"city": (row.get("address") or {}).get("city")}),
            )
            added.append(case)
        result.append((case, ship))
    if added:
        s.add_all(added)
        await s.flush()
        for case in added:
            record(s, case, "received" if case.state == "received" else "eligibility_review")
    return result


async def poll_page(tms):
    async with tms.db() as s:
        page = (await s.get(Tenant, tms.tenant)).page
    rows, nxt = await tms.page(page)
    async with tms.db.begin() as s:
        t = await s.get(Tenant, tms.tenant, with_for_update=True)
        if t.page != page:
            return None
        await ingest(s, tms, rows)
        t.page = nxt or 1
    return nxt


async def start(tms, awb):
    row = await tms.latest(awb)
    if not row:
        raise LookupError()
    state = await tms.shipment(awb)
    async with tms.db.begin() as s:
        await s.get(Tenant, tms.tenant, with_for_update=True)
        [(c, ship)] = await ingest(s, tms, [row])
        if await paused_for(s, ship):
            record(s, c, "outbound_paused")
            return c.id, []
        if await blocked(s, ship) or state.get("opted_out") is True:
            if c.state == "received":
                c.state = "suppressed"
                record(s, c, "suppressed")
            return c.id, []
        if c.state != "received":
            active = (
                c.state == "collecting"
                and ship.current_event == c.event
                and not c.owner
                and state.get("status") == "NDR"
                and state.get("opted_out") is False
            )
            return c.id, ([greeting(c)] if active else [])
        if state.get("status") != "NDR" or state.get("opted_out") is not False:
            c.state = "review"
            record(s, c, "stale_or_unknown")
            return c.id, []
        if ship.current_event and ship.current_event != c.event:
            old = await s.scalar(
                select(Case).where(Case.shipment == ship.id, Case.event == ship.current_event)
            )
            if old.failed_at >= c.failed_at or old.state in ("pending", "review"):
                c.state = "review"
                record(s, c, "event_conflict")
                return c.id, []
        ship.current_event = c.event
        ship.eligible_at = ship.eligible_at or c.failed_at
        c.state = "collecting"
        record(s, c, "eligible")
        record(s, c, "opening_posted")
        c.question = c.reason
        memory = tms.vault.open(c.memory) if c.memory else {}
        memory["city"] = memory.get("city") or (state.get("address") or {}).get("city")
        c.memory = tms.vault.seal(memory)
        schedule(c, datetime.now(IST))
        opening = greeting(c)
        save(s, tms.vault, c, "agent", opening)
        return c.id, [opening]


async def propose(db, vault, cid, action, body, expected_revision):
    validate(action, body)
    if action == "opt-out":
        raise Conflict()
    async with db.begin() as s:
        c, ship = await locked(s, cid)
        if (
            c.state not in ("collecting", "awaiting")
            or c.owner
            or c.revision != expected_revision
            or ship.current_event != c.event
            or await blocked(s, ship)
        ):
            raise Conflict()
        if not allows(c.brand, action):
            raise Conflict()
        c.revision += 1
        c.proposal = vault.seal([action, body])
        c.state = "awaiting"
        record(s, c, "read_back_" + action)
        return c.revision


async def enqueue(
    db, vault, cid, revision=None, *, stop=False, expected_turn=None, acknowledge=False
):
    async with db.begin() as s:
        c, ship = await locked(s, cid)
        if expected_turn is not None and c.turn_no != expected_turn:
            raise Conflict()
        c.reminder = c.deadline = None
        if stop:
            if await blocked(s, ship):
                return None
            s.add(Suppression(tenant=ship.tenant, recipient=ship.recipient))
            # Cancel only unsent changes. A dispatched write still needs reconciliation.
            outstanding = await s.execute(
                select(Write, Case)
                .join(Case, Case.id == Write.case)
                .join(Shipment, Case.shipment == Shipment.id)
                .where(
                    Shipment.tenant == ship.tenant,
                    Shipment.recipient == ship.recipient,
                    Write.state == "pending",
                    Write.tries == 0,
                    Write.action != "opt-out",
                )
                .with_for_update(of=Write)
            )
            for pending, other in outstanding:
                pending.state = "cancelled"
                pending.lease = pending.expires = None
                other.state = "suppressed"
                record(s, other, "cancelled_on_stop", pending)
            c.revision += 1
            c.proposal = None
            action, body = "opt-out", {}
            c.state = "suppressed"
            c.owner = None
            record(s, c, "stop")
        else:
            if (
                await blocked(s, ship)
                or c.owner
                or c.revision != revision
                or ship.current_event != c.event
            ):
                raise Conflict()
            if c.state in ("pending", "confirmed"):
                return await s.scalar(
                    select(Write.key).where(Write.case == cid, Write.revision == revision)
                )
            if c.state != "awaiting":
                raise Conflict()
            action, body = vault.open(c.proposal)
            if not allows(c.brand, action) or await paused_for(s, ship):
                raise Conflict()
            validate(action, body)
            c.state = "pending"
            record(s, c, "customer_confirmed")
        key = vault.digest("write", ship.tenant, ship.awb, c.event, c.revision, action, body)
        s.add(Write(key=key, case=c.id, revision=c.revision, body=vault.seal(body), action=action))
        record(s, c, "pending_" + action)
        if acknowledge and not stop:
            # The pending notice and its intended write must survive or roll back together.
            c.question = "write_pending"
            save(s, vault, c, "agent", say(c.language, "pending"))
            record(s, c, "reply_pending")
        return key
