"""Each dispatch claims one durable intent. No database lock survives a network wait."""

import random
from datetime import timedelta

from sqlalchemy import func, or_, select

from .copybook import say
from .db import Case, Shipment, Write, record, uid
from .policy import allows, paused_for, save
from .tms import TMS, Rejected, Unavailable
from .workflow import Conflict, blocked, locked, validate

EVENTS = {
    "reattempt": "REATTEMPT_SCHEDULED",
    "payment-mode": "PAYMENT_LINK_SENT",
    "address": "ADDRESS_UPDATED",
    "rto": "RTO_CONFIRMED",
    "opt-out": "CUSTOMER_OPTED_OUT",
}
ACTIVE = ("pending", "sent")


def matches(obj, action, body):
    if action == "reattempt":
        nxt = obj.get("next_attempt") or {}
        return (
            obj.get("status") == "REATTEMPT_SCHEDULED"
            and isinstance(nxt, dict)
            and all(nxt.get(k) == body[k] for k in ("date", "slot"))
        )
    if action == "address":
        address = obj.get("address")
        return isinstance(address, dict) and all(address.get(k) == v for k, v in body.items())
    if action == "payment-mode":
        return obj.get("payment_mode") in ("PREPAID_PENDING", "PREPAID")
    if action == "rto":
        return obj.get("status") == "RTO_CONFIRMED"
    return action == "opt-out" and obj.get("opted_out") is True


def observation(vault, obj, action, body, w):
    timeline = obj["timeline"]
    if not timeline or any(not isinstance(e, dict) or not e.get("event") for e in timeline):
        return "review"
    if matches(obj, action, body):
        if action == "opt-out":
            return "confirmed"
        # A matching state alone might predate this request. Require our saved history
        # followed by a single matching effect. Ambiguous changes stay with operators.
        if (
            w.tries
            and vault.digest("history", timeline[:-1]) == w.baseline
            and timeline[-1]["event"] == EVENTS[action]
        ):
            return "confirmed"
        return "review"
    if w.tries and vault.digest("history", timeline) != w.baseline:
        return "review"
    if action != "opt-out" and (
        obj.get("status") != "NDR"
        or obj.get("opted_out") is not False
        or obj.get("next_attempt") is not None
    ):
        return "review"
    if action == "opt-out" and obj.get("opted_out") is not False:
        return "review"
    if action == "reattempt" and "next_attempt" not in obj:
        return "review"
    if action == "address" and not isinstance(obj.get("address"), dict):
        return "review"
    if action == "payment-mode" and obj.get("payment_mode") != "COD":
        return "review"
    return "absent"


class Dispatcher:
    def __init__(self, db, vault, http):
        self.db, self.vault, self.http = db, vault, http

    async def claim(self, key):
        async with self.db.begin() as s:
            q = (
                select(Write, Case, Shipment, func.clock_timestamp())
                .join(Case, Case.id == Write.case)
                .join(Shipment, Shipment.id == Case.shipment)
                .where(
                    Write.state.in_(ACTIVE),
                    Write.due <= func.statement_timestamp(),
                    or_(Write.lease.is_(None), Write.expires <= func.statement_timestamp()),
                )
            )
            if key:
                q = q.where(Write.key == key)
            row = (
                await s.execute(
                    q.order_by(Write.due).limit(1).with_for_update(of=Write, skip_locked=True)
                )
            ).one_or_none()
            if not row:
                return None
            w, c, ship, now = row
            w.lease = uid()
            w.expires = now + timedelta(seconds=90)
            record(s, c, "claimed", w)
            return w, ship, c.event

    async def change(self, w, state, reason, delay=0, baseline=None):
        async with self.db.begin() as s:
            case, ship = await locked(s, w.case)
            row = await s.get(Write, w.key, with_for_update=True)
            now = await s.scalar(select(func.clock_timestamp()))
            if row.lease != w.lease or row.expires <= now:
                return "pending"
            current = case.revision == row.revision and case.state == "pending"
            if state == "dispatch":
                if row.action != "opt-out" and (
                    not current
                    or await paused_for(s, ship)
                    or not allows(case.brand, row.action)
                    or ship.current_event != case.event
                    or case.owner
                    or await blocked(s, ship)
                ):
                    state, reason = ("review" if row.tries else "cancelled"), "dispatch_blocked"
                else:
                    row.baseline = baseline
                    row.tries += 1
                    w.tries = row.tries
                    w.baseline = baseline
                    row.state = "sent"
                    record(s, case, "sent", row)
                    return "dispatch"
            if state == "defer":
                row.failures += 1
                if row.failures >= 8:
                    state = "review"
                else:
                    state = row.state
                    backoff = min(8, 0.5 * 2 ** (row.failures - 1))
                    row.due = now + timedelta(
                        seconds=max(delay, random.uniform(backoff / 2, backoff))
                    )
            row.state = state
            row.lease = row.expires = None
            if state not in ACTIVE:
                row.evidence = reason
                if current:
                    case.state = state
                    if state == "confirmed" and row.action != "opt-out":
                        if case.committed:
                            case.amendments += 1
                        case.committed = case.proposal
            record(s, case, reason, row)
            # Commit the delayed in-chat receipt in the same transaction as its terminal
            # write. A replay cannot claim a terminal row or post a second receipt.
            if (
                current
                and state not in ACTIVE
                and row.action != "opt-out"
                and case.question in ("write_pending", "address_review")
                and not case.owner
                and ship.current_event == case.event
                and not await blocked(s, ship)
                and not await paused_for(s, ship)
            ):
                followup = case.question == "address_review"
                code = "ok_" + row.action if state == "confirmed" else "write_review"
                reply = say(case.language, code, self.vault.open(row.body))
                if followup:
                    case.state = "review"
                elif state == "confirmed":
                    case.question = "more"
                    reply += " " + say(case.language, "more")
                else:
                    case.question = "write_review"
                    case.state = "review"
                case.turn_no += 1
                save(s, self.vault, case, "agent", reply)
                record(s, case, "delayed_" + code, row)
            return state

    async def run(self, key=None):
        item = await self.claim(key)
        if not item:
            if not key:
                return None
            async with self.db() as s:
                return (await s.get(Write, key)).state
        w, ship, event = item
        client = TMS(self.db, self.vault, self.http, ship.tenant)
        body = self.vault.open(w.body)
        try:
            obj = await client.shipment(ship.awb)
            result = observation(self.vault, obj, w.action, body, w)
            if result != "absent":
                return await self.change(
                    w, result, "reconciled" if result == "confirmed" else "uncertain"
                )
            if w.tries >= 3:
                return await self.change(w, "review", "attempt_limit")
            validate(w.action, body)
            if w.action != "opt-out":
                if w.action == "address" and not await client.serviceable(body["pincode"]):
                    return await self.change(w, "rejected", "pin_unserviceable")
                latest = await client.latest(ship.awb)
                if not latest or latest.get("ndr_id") != event:
                    return await self.change(w, "review", "stale_event")
            # Budget before marking sent. Waiting for quota must never exhaust write attempts.
            reservation = await client.reserve(False)
            outcome = await self.change(
                w, "dispatch", "ready", baseline=self.vault.digest("history", obj["timeline"])
            )
            if outcome != "dispatch":
                return outcome
            try:
                receipt = await client.send(ship.awb, w.action, w.key, body, reservation)
                if receipt.get("awb") == ship.awb and matches(receipt, w.action, body):
                    return await self.change(w, "confirmed", "receipt_verified")
            except Unavailable as exc:
                if exc.delay > 1:
                    return await self.change(w, "defer", "wait_before_check", exc.delay)
            except Rejected:
                return await self.change(w, "rejected", "write_rejected")
            # Lost or incomplete response. Never POST again in this call.
            obj = await client.shipment(ship.awb)
            result = observation(self.vault, obj, w.action, body, w)
            if result == "confirmed":
                return await self.change(w, "confirmed", "reconciled")
            if result == "review":
                return await self.change(w, "review", "uncertain")
            return await self.change(w, "defer", "retry_due")
        except Unavailable as exc:
            return await self.change(w, "defer", "unavailable", exc.delay)
        except (Conflict, Rejected):
            return await self.change(w, "review", "validation_or_read_failed")
