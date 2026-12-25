"""Isolated practice shipments. Demo IDs cannot overlap the sandbox's hex tenant hashes."""

from datetime import datetime, timedelta

from sqlalchemy import delete, func, select

from . import workflow
from .copybook import say
from .db import Audit, Case, Message, Reservation, Shipment, Suppression, Tenant, Write, uid
from .outbox import EVENTS
from .policy import greeting, schedule
from .tms import Rejected

# AWB suffix, brand, reason, language, elapsed minutes, initial conversation
SAMPLES = (
    ("1047", "Northstar", "CUSTOMER_NOT_REACHABLE", "en", 9, "proposal"),
    ("1102", "Studio Clay", "ADDRESS_ISSUE", "hinglish", 8, "human"),
    ("1130", "Fable", "COD_NOT_READY", "hi", 7, ""),
    ("1148", "Northstar", "FUTURE_DELIVERY_REQUESTED", "ta", 6, ""),
    ("1159", "Paper Lane", "CUSTOMER_REFUSED", "en", 4, ""),
    ("1172", "Fable", "ADDRESS_ISSUE", "en", 3, ""),
    ("1185", "Studio Clay", "COD_NOT_READY", "en", 2, ""),
    ("1065", "Paper Lane", "CUSTOMER_NOT_REACHABLE", "hi", 5, "human"),
    ("1028", "Fable", "COD_NOT_READY", "en", 25, "prepaid"),
    ("1014", "Northstar", "FUTURE_DELIVERY_REQUESTED", "en", 30, "slot"),
    ("1009", "Studio Clay", "COD_NOT_READY", "hinglish", 41, "prepaid"),
    ("1002", "Paper Lane", "FUTURE_DELIVERY_REQUESTED", "en", 51, "slot"),
)


def next_day():
    day = workflow.today() + timedelta(days=1)
    return day + timedelta(days=day.weekday() == 6)


def apply(obj, action, body, key):
    if any(entry.get("key") == key for entry in obj["timeline"]):
        return
    obj["timeline"].append({"event": EVENTS[action], "key": key})
    if action == "reattempt":
        obj.update(status=EVENTS[action], next_attempt=body)
    elif action == "address":
        obj["address"] = body
    elif action == "payment-mode":
        obj["payment_mode"] = "PREPAID_PENDING"
    elif action == "rto":
        obj["status"] = EVENTS[action]
    elif action == "opt-out":
        obj["opted_out"] = True


async def simulate(tms, path, params, key, body):
    parts = path.split("/")
    if parts[0] == "pincodes":
        return {
            "pincode": parts[1],
            "serviceable": parts[1] in {"560001", "400001", "110001", "600001"},
        }
    awb = params["awb"] if path == "ndr" else parts[1]
    async with tms.db.begin() as s:
        ship = await s.scalar(
            select(Shipment)
            .where(Shipment.tenant == tms.tenant, Shipment.awb == awb)
            .with_for_update()
        )
        if not ship or not ship.demo_state:
            raise Rejected(404)
        if path == "ndr":
            return {
                "data": [
                    {
                        "awb": awb,
                        "ndr_id": ship.current_event,
                        "status": "open",
                        "attempted_at": ship.eligible_at.isoformat(),
                    }
                ],
                "next_page": None,
            }
        obj = tms.vault.open(ship.demo_state)
        if key:
            apply(obj, parts[2], body, key)
            ship.demo_state = tms.vault.seal(obj)
        return obj


async def seed(s, vault, tenant):
    now = datetime.now(workflow.IST)
    s.add(Tenant(id=tenant, credential=vault.seal("practice")))
    await s.flush()
    ships, cases, history = [], [], []
    for suffix, brand, reason, lang, minutes, kind in SAMPLES:
        at = now - timedelta(minutes=minutes)
        awb = "DL-" + suffix
        ship = Shipment(
            id=uid(), tenant=tenant, recipient=uid(), awb=awb, eligible_at=at, current_event=uid()
        )
        obj = {
            "awb": awb,
            "status": "NDR",
            "payment_mode": "COD",
            "next_attempt": None,
            "address": {"city": "Bengaluru"},
            "opted_out": False,
            "timeline": [{"event": "NDR"}],
        }
        ships.append(ship)
        c = Case(
            id=uid(),
            shipment=ship.id,
            event=ship.current_event,
            failed_at=at,
            brand=brand,
            reason=reason,
            language=lang,
            state="collecting",
            question=reason,
            turn_no=0,
            revision=0,
            memory=vault.seal({"city": "Bengaluru"}),
        )
        cases.append(c)

        def event(step, seconds=0, c=c, at=at):
            history.append(
                Audit(case=c.id, at=at + timedelta(seconds=seconds), step=step, revision=c.revision)
            )

        def add(role, text, seconds, c=c, at=at):
            history.append(
                Message(
                    case=c.id,
                    turn=c.turn_no,
                    role=role,
                    at=at + timedelta(seconds=seconds),
                    content=vault.seal(text),
                    route="sample",
                )
            )

        event("eligible")
        event("opening_posted", 1)
        add("agent", greeting(c), 1)
        schedule(c, now)
        if kind:
            c.turn_no = 1
            event("inbound", 65)
            if kind == "human":
                add(
                    "customer",
                    "Operator se baat karni hai" if lang == "hinglish" else "इंसान से बात करनी है",
                    65,
                )
                add("agent", say(lang, "handoff"), 67)
                event("reply_handoff", 67)
                c.state = "review"
                c.reminder = c.deadline = None
            else:
                prepaid = kind == "prepaid"
                action = "payment-mode" if prepaid else "reattempt"
                body = (
                    {"mode": "prepaid"}
                    if prepaid
                    else {"date": str(next_day()), "slot": "morning", "note": "Customer confirmed"}
                )
                add(
                    "customer",
                    "Prepaid" if prepaid else f"Could you try {next_day():%A} morning?",
                    65,
                )
                c.revision = 1
                c.state = "awaiting"
                c.question = action
                c.proposal = vault.seal([action, body])
                c.memory = vault.seal({"city": "Bengaluru", "fields": body, "last": [action, body]})
                add("agent", say(lang, action, body), 68)
                event("read_back_" + action, 68)
                schedule(c, now)
                if kind != "proposal":
                    c.state = "confirmed"
                    c.turn_no = 2
                    c.committed = c.proposal
                    c.deadline = c.reminder = None
                    seconds = (minutes // 3) * 60
                    add("customer", "Haan" if lang == "hinglish" else "Yes", seconds)
                    event("customer_confirmed", seconds)
                    key = uid()
                    apply(obj, action, body, key)
                    history.append(
                        Write(
                            case=c.id,
                            key=key,
                            action=action,
                            body=vault.seal(body),
                            revision=1,
                            state="confirmed",
                            tries=1,
                            evidence="sample",
                        )
                    )
                    event("pending_" + action, seconds)
                    event("sent", seconds + 1)
                    event("receipt_verified", seconds + 2)
                    add(
                        "agent",
                        say(lang, "ok_" + action, body) + " " + say(lang, "more"),
                        seconds + 3,
                    )
        ship.demo_state = vault.seal(obj)
    # Flush by dependency layer. Avoid a separate database round trip for every fixture.
    for batch in (ships, cases, history):
        s.add_all(batch)
        await s.flush()


async def expire(db):
    """Remove only expired local fixtures, with a grace period past cookie expiry."""
    async with db.begin() as s:
        expired = (
            select(Shipment.tenant)
            .where(Shipment.tenant.startswith("demo:"))
            .group_by(Shipment.tenant)
            .having(func.max(Shipment.eligible_at) < func.now() - timedelta(hours=25))
        )
        tenants = (
            await s.scalars(
                select(Tenant.id)
                .where(Tenant.id.in_(expired))
                .limit(5)
                .with_for_update(skip_locked=True)
            )
        ).all()
        if not tenants:
            return
        ships = select(Shipment.id).where(Shipment.tenant.in_(tenants))
        cases = select(Case.id).where(Case.shipment.in_(ships))
        for model in (Message, Audit, Write):
            await s.execute(delete(model).where(model.case.in_(cases)))
        await s.execute(delete(Case).where(Case.shipment.in_(ships)))
        for model in (Shipment, Suppression, Reservation):
            await s.execute(delete(model).where(model.tenant.in_(tenants)))
        await s.execute(delete(Tenant).where(Tenant.id.in_(tenants)))
