"""Own turn sequencing in PostgreSQL. Do slow work only outside transactions."""

import re
from datetime import datetime

from sqlalchemy import or_, select

from . import workflow
from .agent import NO, YES, Plan, interpret, is_stop, switch_language
from .copybook import language, normal, say
from .db import Audit, Case, Message, record
from .extract import classify, mask
from .outbox import Dispatcher
from .policy import BUSINESS, allows, locale, paused_for, policy, save, schedule
from .tms import TMS, Rejected, Unavailable
from .workflow import IST, Conflict, blocked, enqueue, locked, validate

SILENT = {"messages": []}


def message(text):
    return {"messages": [{"text": text}]}


async def confirm(db, vault, http, snapshot, background):
    try:
        key = await enqueue(
            db,
            vault,
            snapshot.id,
            snapshot.revision,
            expected_turn=snapshot.turn_no,
            acknowledge=background is not None,
        )
    except Conflict:
        async with db.begin() as s:
            c, ship = await locked(s, snapshot.id)
            if (
                c.turn_no != snapshot.turn_no
                or await blocked(s, ship)
                or c.owner
                or await paused_for(s, ship)
            ):
                return SILENT
            c.state = "review"
            record(s, c, "revalidate_failed")
            reply = say(c.language, "review")
            save(s, vault, c, "agent", reply)
            return message(reply)
    if background is not None:
        # The normal outbox worker can recover a crash before this immediate wake.
        background.add_task(Dispatcher(db, vault, http).run, key)
        return message(say(snapshot.language, "pending"))
    await Dispatcher(db, vault, http).run(key)
    async with db.begin() as s:
        c, ship = await locked(s, snapshot.id)
        if (
            c.turn_no != snapshot.turn_no
            or c.owner
            or await paused_for(s, ship)
            or await blocked(s, ship)
            or c.event != ship.current_event
        ):
            return SILENT
        # Re-read under the case lock. A scheduled worker may already have finished.
        action, body = vault.open(snapshot.proposal)
        code = (
            "ok_" + action
            if c.state == "confirmed"
            else ("pending" if c.state == "pending" else "write_review")
        )
        reply = say(c.language, code, body)
        if c.state == "pending":
            c.question = "write_pending"
        if c.state == "confirmed":
            reply += " " + say(c.language, "more")
            c.question = "more"
        save(s, vault, c, "agent", reply)
        record(s, c, "reply_" + code)
        return message(reply)


async def check_address(tms, plan):
    if plan.code != "address":
        return plan
    try:
        validate("address", plan.fields)
        if not await tms.serviceable(plan.fields["pincode"]):
            return Plan("pin", {k: v for k, v in plan.fields.items() if k != "pincode"})
    except (Unavailable, Rejected, Conflict):
        return Plan("review")
    return plan


async def delivery_status(tms, awb):
    """Read the current shipment. A customer instruction cannot authorize this status."""
    try:
        obj = await tms.shipment(awb)
    except (Unavailable, Rejected):
        return Plan("status_unknown")
    state = obj.get("status")
    if state == "REATTEMPT_SCHEDULED":
        nxt = obj.get("next_attempt") or {}
        if isinstance(nxt, dict) and nxt.get("slot") in workflow.SLOTS:
            try:
                day = datetime.strptime(nxt["date"], "%Y-%m-%d").date()
            except (ValueError, KeyError, TypeError):
                return Plan("status_unknown")
            return Plan("ok_reattempt", {"date": str(day), "slot": nxt["slot"]})
    return Plan(
        {"NDR": "status_ndr", "DELIVERED": "status_delivered", "RTO_CONFIRMED": "ok_rto"}.get(
            state, "status_unknown"
        )
    )


async def turn(db, vault, http, cid, value, *, stamp=None, client_id=None, background=None):
    if is_stop(value):
        key = await enqueue(db, vault, cid, stop=True)
        if key:
            await Dispatcher(db, vault, http).run(key)
        return SILENT
    v = normal(value)
    affirm = v in YES and not value.strip().endswith("?")
    async with db.begin() as s:
        c, ship = await locked(s, cid)
        if client_id and await s.scalar(
            select(Message.id).where(Message.case == cid, Message.client_id == client_id)
        ):
            return SILENT
        if stamp is not None and stamp != (c.turn_no, c.revision, c.state, c.owner, c.reminded):
            raise Conflict()
        if await blocked(s, ship) or c.state == "suppressed":
            if v == "start":
                record(s, c, "reconsent_requested")
            return SILENT
        # Only the timeout queue can resume on a late inbound message. Explicit
        # handoffs, unsafe writes and human-owned conversations stay protected.
        if c.state == "review" and not c.owner and c.event == ship.current_event:
            last = await s.scalar(
                select(Audit.step).where(Audit.case == cid).order_by(Audit.id.desc()).limit(1)
            )
            if (
                last == "silence_handoff"
                and ship.tenant.startswith("demo:")
                and not await paused_for(s, ship)
            ):
                c.state = "collecting"
                c.proposal = None
                c.revision += 1
                c.clarifications = 0
                record(s, c, "late_customer_returned")
        c.turn_no += 1
        c.deadline = c.reminder = None
        save(s, vault, c, "customer", value, client_id=client_id)
        record(s, c, "inbound")
        switch = switch_language(v)
        if (
            switch
            and c.event == ship.current_event
            and c.state not in ("closed", "cancelled", "rejected")
        ):
            c.pinned = True
            c.language = locale(c.brand, switch)
            record(s, c, "language_" + c.language)
        # A second request cannot silently overwrite a pending or accepted write.
        if (
            not c.owner
            and c.event == ship.current_event
            and c.state in ("pending", "confirmed", "review")
            and re.search(r"\baddress\b|\bpata\b|पता|முகவரி", v)
            and c.question != "address_review"
            and not await paused_for(s, ship)
        ):
            if c.state != "pending":
                c.state = "review"
            c.question = "address_review"
            record(s, c, "address_review_requested")
            reply = say(c.language, "address_review")
            save(s, vault, c, "agent", reply)
            return message(reply)
        if (
            c.owner
            or c.state in ("review", "closed", "cancelled", "rejected")
            or ship.current_event != c.event
        ):
            return SILENT
        if await paused_for(s, ship):
            c.state = "review"
            record(s, c, "paused_for_ops")
            return SILENT
        if not c.pinned:
            c.language = locale(c.brand, language(v, c.language))
        if c.state == "pending":
            if c.question != "address_review":
                c.question = "write_pending"
            reply = say(c.language, "pending")
            record(s, c, "change_during_pending_review")
            save(s, vault, c, "agent", reply)
            return message(reply)
        if c.state == "confirmed" and c.committed:

            def respond(code):
                c.question = code
                reply = say(c.language, code)
                save(s, vault, c, "agent", reply)
                record(s, c, "reply_" + code)
                return message(reply)

            if v in NO - {"change", "change it", "badlein"} or v in {
                "no thanks",
                "no thank you",
                "nothing else",
                "thanks",
                "thank you",
                "बस",
                "வேண்டாம்",
            }:
                return respond("thanks")
            if switch:
                return respond("more")
            if affirm:
                # A new yes answers the follow-up. Never resubmit an accepted proposal.
                return respond("describe_issue")
            if v in {
                "yes i need help",
                "another issue",
                "more help",
                "help",
                "human",
                "operator",
                "support",
                "madad",
                "सहायता",
                "உதவி",
            }:
                c.state = "review"
                return respond("handoff")
            if vault.open(c.committed)[0] == "rto":
                return SILENT
        waiting = c.state == "awaiting"
        authorized = (
            affirm and c.state in ("awaiting", "pending", "confirmed") and c.proposal is not None
        )
        memory = vault.open(c.memory) if c.memory else {}
        prior = memory.get("fields", {}).copy()
        if memory.get("city"):
            prior.setdefault("city", memory["city"])
        if not authorized and waiting and not switch:
            # Revoke the old read-back before a slow new extraction or PIN check.
            c.revision += 1
            c.state = "collecting"
            c.proposal = None
            record(s, c, "proposal_withdrawn")
        if not authorized:
            status = v in {
                "status",
                "track my order",
                "where is my order",
                "delivery status",
                "where is my parcel",
                "स्थिति",
                "நிலை",
            }
            if status:
                plan = Plan("fetch_status")
            elif switch and waiting:
                action, body = vault.open(c.proposal)
                plan = Plan(action, body)
            elif switch:
                plan = Plan(c.reason)
            elif v in {
                "repeat",
                "repeat that",
                "what did i choose",
                "पहले क्या चुना",
                "மீண்டும்",
            } and memory.get("last"):
                action, body = memory["last"]
                plan = Plan(action, body)
            else:
                plan = interpret(
                    value, workflow.today(), prior, menu=c.question == "menu", waiting=waiting
                )
            if plan.code in ("no", "yes"):
                plan = Plan("menu")
            if plan.code == "unknown" and ship.tenant.startswith("demo:"):
                plan = Plan("menu")
            if plan.code not in ("unknown", "address", "fetch_status"):
                return finish(s, vault, c, plan, memory, value, switch)
            # Keep a recovery deadline while the connection is released for external I/O.
            schedule(c, datetime.now(IST))
            c.reminder = None
    if authorized:
        return await confirm(db, vault, http, c, background)
    if plan.code == "unknown":
        plan = await classify(value, c.language, workflow.today(), memory.get("recent", []))
    elif plan.code == "fetch_status":
        plan = await delivery_status(TMS(db, vault, http, ship.tenant), ship.awb)
    plan = await check_address(TMS(db, vault, http, ship.tenant), plan)
    async with db.begin() as s:
        current, ship = await locked(s, cid)
        if (
            current.turn_no != c.turn_no
            or current.revision != c.revision
            or current.state != c.state
            or current.owner
            or await paused_for(s, ship)
            or ship.current_event != current.event
            or await blocked(s, ship)
        ):
            record(s, current, "late_result_discarded")
            return SILENT
        return finish(s, vault, current, plan, memory, value, switch)


def finish(s, vault, current, plan, memory, value, switch):
    code = plan.code
    if code in BUSINESS:
        try:
            validate(code, plan.fields)
        except Conflict:
            code = "invalid_day" if code == "reattempt" else "review"
    if (
        code == "reattempt"
        and plan.fields["date"] == str(workflow.today())
        and not policy(current.brand).get("same_day_verified", False)
    ):
        code = "review"
    if code in BUSINESS and not allows(current.brand, code):
        code = "review"
    if current.committed and code in BUSINESS:
        previous, _ = vault.open(current.committed)
        if (
            current.amendments >= 2
            or previous != code
            or code not in policy(current.brand).get("amendable", [])
        ):
            code = "review"
    if code in ("pin", "invalid_day", "menu") and not switch:
        current.clarifications += 1
        if current.clarifications >= 2 and (code != "menu" or plan.route != "local"):
            code = "review"
    elif code in BUSINESS:
        current.clarifications = 0
    current.reminder = current.deadline = None
    if code in BUSINESS:
        current.revision += 1
        current.proposal = vault.seal([code, plan.fields])
        memory["last"] = [code, plan.fields]
        current.state = "awaiting"
        record(s, current, "read_back_" + code)
    elif code in ("close_politely", "review", "handoff"):
        current.state = "closed" if code == "close_politely" else "review"
        current.proposal = None
    elif current.state != "confirmed":
        current.state = "collecting"
    if current.state in ("collecting", "awaiting"):
        schedule(current, datetime.now(IST))
    current.question = code
    if plan.fields or code in ("menu", "invalid_day", "pin"):
        memory["fields"] = plan.fields
    memory["recent"] = (memory.get("recent", []) + [{"input": mask(value), "prompt": code}])[-2:]
    current.memory = vault.seal(memory)
    text = say(current.language, code, plan.fields)
    save(s, vault, current, "agent", text, plan.route)
    record(s, current, "reply_" + code)
    return message(text)


async def timers(db, vault, http, now=None):
    """Persist one silent in-chat reminder. A late worker hands off without a catch-up send."""
    now = now or datetime.now(IST)
    async with db() as s:
        due = (
            await s.scalars(
                select(Case.id)
                .where(or_(Case.deadline <= now, Case.reminder <= now))
                .order_by(Case.deadline)
                .limit(10)
            )
        ).all()
    for cid in due:
        async with db.begin() as s:
            c, ship = await locked(s, cid)
            if (
                c.owner
                or c.state not in ("collecting", "awaiting")
                or c.event != ship.current_event
                or await blocked(s, ship)
            ):
                c.deadline = c.reminder = None
                continue
            if c.deadline and c.deadline <= now:
                c.state = "review"
                c.deadline = c.reminder = None
                record(s, c, "silence_handoff")
                continue
            if await paused_for(s, ship) or c.reminded or not c.reminder or c.reminder > now:
                continue
        try:
            state = await TMS(db, vault, http, ship.tenant).shipment(ship.awb)
        except (Unavailable, Rejected):
            continue
        async with db.begin() as s:
            current, ship = await locked(s, cid)
            if (
                current.turn_no != c.turn_no
                or current.reminded
                or current.owner
                or await paused_for(s, ship)
                or not current.reminder
                or current.reminder > now
                or current.event != ship.current_event
                or current.state not in ("awaiting", "collecting")
                or await blocked(s, ship)
            ):
                continue
            if state.get("status") != "NDR" or state.get("opted_out") is not False:
                current.state = "review"
                current.deadline = current.reminder = None
                record(s, current, "reminder_blocked")
                continue
            current.reminded = True
            current.reminder = None
            save(s, vault, current, "reminder", say(current.language, "reminder"))
            record(s, current, "reminder_posted")
