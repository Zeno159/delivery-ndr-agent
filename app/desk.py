"""Same-origin review desk and customer simulator. No evaluator tenant enumeration."""

import json
import os
import secrets
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Literal
from uuid import UUID

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import load_only

from . import demo, workflow
from .agent import is_stop
from .chat import turn
from .copybook import say
from .db import Audit, Case, Feedback, Message, Shipment, Suppression, Tenant, Write, record, uid
from .extract import cooldown
from .outbox import ACTIVE, Dispatcher
from .policy import greeting, paused, paused_for, save, schedule
from .tms import TMS
from .workflow import IST, Conflict, blocked, locked

COOKIE = "ndr_desk"
TTL = 86400
CODES = ("FUTURE_DELIVERY_REQUESTED", "ADDRESS_ISSUE", "COD_NOT_READY", "CUSTOMER_REFUSED", "menu")
ACTIONS = ("address", "payment-mode", "reattempt")


class Login(BaseModel):
    token: SecretStr | None = None


class OpenShipment(BaseModel):
    awb: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")


class Version(BaseModel):
    version: str = Field(max_length=100)


class Input(Version):
    text: str = Field(min_length=1, max_length=2000)
    client_id: UUID
    acknowledge_early: bool = False


class Command(Version):
    action: Literal["claim", "send", "release", "close", "handoff", "transfer"]
    template: str = "menu"
    reason: Literal["no_reply", "disputed", "duplicate", "other"] = "other"


class Rating(BaseModel):
    stars: int = Field(ge=1, le=5, strict=True)
    comment: str = Field(default="", max_length=600)


def feedback_data(f):
    if f is None:
        return None
    return {"stars": f.stars, "sentiment": f.sentiment, "issue": f.issue, "source": f.source}


def operator_name(vault, actor):
    names = ("Asha", "Kiran", "Neha", "Rahul", "Meera", "Riya", "Arun", "Dev")
    return names[int(vault.digest("alias", actor)[:4], 16) % len(names)]


class Pause(BaseModel):
    paused: bool


def version(vault, c):
    return vault.digest(c.id, c.turn_no, c.revision, c.state, c.owner, c.reminded)


def scope(vault):
    token = os.getenv("OPS_ACCESS_TOKEN", "")
    key = os.getenv("POLL_TMS_KEY", "")
    return vault.digest("ops", token, key) if key and len(token) >= 32 else None


def auth(request, vault):
    try:
        data = json.loads(vault.cipher.decrypt(request.cookies.get(COOKIE, "").encode(), ttl=TTL))
        if not data["tenant"].startswith("demo:") and (
            not data["scope"] or data["scope"] != scope(vault)
        ):
            raise HTTPException(401)
        return data["tenant"], data["actor"]
    except (InvalidToken, KeyError, ValueError):
        raise HTTPException(401) from None


async def guard(request: Request):
    if (
        request.headers.get("X-Desk") != "1"
        or request.headers.get("sec-fetch-site") == "cross-site"
    ):
        raise HTTPException(403)


async def checked(s, tenant, cid):
    c, ship = await locked(s, cid)
    if ship.tenant != tenant:
        raise LookupError()
    return c, ship


HELD_CASES = ("pending", "confirmed", "cancelled", "rejected")


def protected_write(case_id):
    return (
        select(Write.key)
        .where(Write.case == case_id, Write.state.in_(("review", "sent", *HELD_CASES)))
        .exists()
    )


async def held(s, c):
    # Preserve receipt evidence. Releasing the bot cannot authorize a competing write.
    return c.state in HELD_CASES or bool(await s.scalar(select(protected_write(c.id))))


def overview(c, ship, actor):
    return {
        "id": c.id,
        "awb": ship.awb,
        "brand": c.brand,
        "reason": c.reason,
        "state": c.state,
        "language": c.language,
        "owner": ("you" if c.owner == actor else "other") if c.owner else None,
        "failed": c.failed_at,
        "current": c.event == ship.current_event,
        "eligible": bool(ship.eligible_at),
    }


def load_only_fields():
    return load_only(
        Case.id,
        Case.reason,
        Case.state,
        Case.brand,
        Case.language,
        Case.owner,
        Case.failed_at,
        Case.event,
    )


async def snapshot(s, tenant, actor):
    now = datetime.now(IST)
    t = await s.get(Tenant, tenant)
    if not t:
        raise HTTPException(401)
    demo_mode = tenant.startswith("demo:")
    rows = (
        await s.execute(
            select(Case, Shipment, Feedback)
            .join(Shipment, Case.shipment == Shipment.id)
            .outerjoin(Feedback, Feedback.case == Case.id)
            .options(
                load_only_fields(),
                load_only(Shipment.id, Shipment.awb, Shipment.eligible_at, Shipment.current_event),
                load_only(
                    Feedback.case,
                    Feedback.stars,
                    Feedback.sentiment,
                    Feedback.issue,
                    Feedback.source,
                ),
            )
            .where(Shipment.tenant == tenant)
            .order_by(Case.failed_at.desc(), Case.id)
        )
    ).all()
    items = {
        c.id: {**overview(c, ship, actor), "feedback": feedback_data(f)} for c, ship, f in rows
    }
    rows = [(c, ship) for c, ship, _ in rows]
    eligible = {ship.id: ship.eligible_at for c, ship in rows if ship.eligible_at}
    ids = {c.id: ship.id for c, ship in rows}
    writes = (
        await s.execute(
            select(Write.case, Write.state, Write.action, Write.tries, Write.evidence)
            .join(Case)
            .join(Shipment)
            .where(Shipment.tenant == tenant)
            .order_by(Write.revision)
        )
    ).all()
    pending = 0
    rescued = set()
    retried = reconciled = 0
    for cid, state, action, tries, evidence in writes:
        retried += tries > 1
        reconciled += evidence == "reconciled"
        items[cid]["action"] = action
        items[cid]["write"] = state
        pending += state in ACTIVE
        if action in ACTIONS and state == "confirmed" and ids[cid] in eligible:
            rescued.add(ids[cid])
    contacted, responded, resolved = set(), set(), {}
    errors = Counter()
    events = (
        await s.execute(
            select(Audit.case, Audit.step, func.min(Audit.at), func.count())
            .join(Case)
            .join(Shipment)
            .where(
                Shipment.tenant == tenant,
                Audit.step.in_(
                    [
                        "reconsent_requested",
                        "opening_posted",
                        "inbound",
                        "customer_confirmed",
                        "unavailable",
                        "write_rejected",
                        "uncertain",
                        "validation_or_read_failed",
                        "attempt_limit",
                        "pin_unserviceable",
                        "retry_due",
                        "wait_before_check",
                    ]
                ),
            )
            .group_by(Audit.case, Audit.step)
        )
    ).all()
    actionable = {cid for cid, _, action, _, _ in writes if action in ACTIONS}
    for cid, step, at, count in events:
        sid = ids[cid]
        if step == "reconsent_requested":
            items[cid]["restart"] = True
        elif step == "opening_posted":
            contacted.add(sid)
        elif step == "inbound":
            responded.add(sid)
        elif step == "customer_confirmed":
            if cid in actionable and sid in eligible:
                resolved[sid] = min(at, resolved.get(sid, at))
        else:
            errors[step] += count
    # Attribute each shipment to its first eligible case once for cohort charts.
    cohorts = {}
    for c, ship in rows:
        if ship.id in eligible and c.failed_at == eligible[ship.id]:
            cohorts[ship.id] = {
                "failed": c.failed_at,
                "reason": c.reason,
                "rescued": ship.id in rescued,
                "responded": ship.id in responded,
            }
    hour = {sid for sid, at in eligible.items() if at >= now - timedelta(hours=1)}
    durations = [max(0, (at - eligible[sid]).total_seconds()) for sid, at in resolved.items()]
    providers = []
    if not demo_mode and os.getenv("MODEL_ENABLED", "").lower() == "true":
        if os.getenv("GROQ_API_KEY"):
            providers += ["small", "large"]
        if os.getenv("GEMINI_API_KEY") and os.getenv("ALLOW_GEMINI_MASKED") == "true":
            providers.append("gemini")
    return {
        "cases": list(items.values()),
        "cohorts": list(cohorts.values()),
        "demo": demo_mode,
        "now": now,
        "paused": t.paused or paused(),
        "locked": paused(),
        "nextDay": demo.next_day(),
        "metrics": {
            "retried": retried,
            "reconciled": reconciled,
            "eligible": len(eligible),
            "contacted": len(contacted & eligible.keys()),
            "responded": len(responded & eligible.keys()),
            "resolved": len(resolved),
            "rescued": len(rescued),
            "seconds": median(durations) if durations else None,
            "hour": len(hour),
            "recent": len(hour & rescued),
            "pending": pending,
            "errors": errors,
        },
        "health": {
            "tms": "Open"
            if t.probe_after and t.probe_after > now
            else "Cooling down"
            if t.cooldown and t.cooldown > now
            else "Probe due"
            if t.probe_after
            else "Closed",
            "model": "Rules only"
            if not providers
            else "Cooling down"
            if any(cooldown.get(k, 0) > time.monotonic() for k in providers)
            else "Configured",
        },
    }


def mount_desk(app, services):
    router = APIRouter(prefix="/api/desk", dependencies=[Depends(guard)])

    @router.post("/session")
    async def session(request: Request, response: Response, login: Login):
        db, vault, http = services()
        if login.token:
            if not scope(vault) or not secrets.compare_digest(
                login.token.get_secret_value().encode(), os.environ["OPS_ACCESS_TOKEN"].encode()
            ):
                raise HTTPException(403)
            tenant = (await TMS.register(db, vault, http, os.environ["POLL_TMS_KEY"])).tenant
        else:
            try:
                auth(request, vault)
                return {"ok": True}
            except HTTPException:
                pass
            if os.getenv("DESK_DEMO", "true").lower() != "true":
                raise HTTPException(401)
            tenant = "demo:" + uid()
            async with db.begin() as s:
                await s.execute(select(func.pg_advisory_xact_lock(57931)))
                if (
                    await s.scalar(
                        select(func.count())
                        .select_from(Tenant)
                        .where(Tenant.id.startswith("demo:"))
                    )
                    >= 250
                ):
                    raise HTTPException(429)
                await demo.seed(s, vault, tenant)
        token = vault.seal({"tenant": tenant, "actor": uid(), "scope": scope(vault)}).decode()
        response.set_cookie(
            COOKIE,
            token,
            max_age=TTL,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https" or os.getenv("COOKIE_SECURE") == "true",
        )
        return {"ok": True}

    @router.post("/logout")
    async def logout(response: Response):
        response.delete_cookie(COOKIE)
        return {"ok": True}

    @router.get("")
    async def desk(request: Request):
        db, vault, _ = services()
        tenant, actor = auth(request, vault)
        async with db() as s:
            return await snapshot(s, tenant, actor)

    @router.post("/open")
    async def opening(request: Request, data: OpenShipment):
        db, vault, http = services()
        tenant, _ = auth(request, vault)
        if tenant.startswith("demo:"):
            raise HTTPException(403)
        cid, _ = await workflow.start(TMS(db, vault, http, tenant), data.awb)
        return {"id": cid}

    @router.post("/cases/{cid}/feedback", status_code=201)
    async def feedback(request: Request, cid: str, data: Rating):
        db, vault, _ = services()
        tenant, _ = auth(request, vault)
        async with db.begin() as s:
            c, ship = await checked(s, tenant, cid)
            if c.state not in (
                "confirmed",
                "closed",
                "suppressed",
                "review",
                "rejected",
                "cancelled",
            ) and not await blocked(s, ship):
                raise Conflict()
            if await s.get(Feedback, cid):
                raise Conflict()
            s.add(
                Feedback(
                    case=cid,
                    stars=data.stars,
                    comment=vault.seal(data.comment.strip()),
                    due=datetime.now(IST) + timedelta(minutes=2),
                )
            )
            record(s, c, "feedback_received")
        return {"ok": True}

    @router.post("/cases/{cid}/restart", status_code=202)
    async def restart(request: Request, cid: str):
        db, vault, _ = services()
        tenant, _ = auth(request, vault)
        async with db.begin() as s:
            c, ship = await checked(s, tenant, cid)
            if not await blocked(s, ship):
                raise Conflict()
            if not await s.scalar(
                select(Audit.id)
                .where(Audit.case == cid, Audit.step == "reconsent_requested")
                .limit(1)
            ):
                record(s, c, "reconsent_requested")
        return {"ok": True}

    @router.get("/cases/{cid}/delivery")
    async def delivery(request: Request, cid: str):
        db, vault, http = services()
        tenant, _ = auth(request, vault)
        async with db() as s:
            _c, ship = await checked(s, tenant, cid)
        obj = await TMS(db, vault, http, tenant).shipment(ship.awb)
        # Allow only status codes and ISO timestamps. Courier notes can contain PII.
        import re

        def code(value):
            return (
                value
                if isinstance(value, str) and re.fullmatch("[A-Z_]{2,48}", value)
                else "UNKNOWN"
            )

        def event(row):
            raw = row.get("at") or row.get("timestamp")
            try:
                at = datetime.fromisoformat(raw)
            except (TypeError, ValueError):
                at = None
            return {"event": code(row.get("event")), "at": at}

        return {
            "status": code(obj.get("status")),
            "events": [event(e) for e in obj["timeline"] if isinstance(e, dict)],
            "checked": datetime.now(IST),
        }

    @router.get("/cases/{cid}")
    async def detail(request: Request, cid: str):
        db, vault, _ = services()
        tenant, actor = auth(request, vault)
        async with db() as s:
            result = (
                await s.execute(
                    select(Case, Shipment, Feedback, Suppression.at, protected_write(Case.id))
                    .join(Shipment, Case.shipment == Shipment.id)
                    .outerjoin(Feedback, Feedback.case == Case.id)
                    .outerjoin(
                        Suppression,
                        (Suppression.tenant == Shipment.tenant)
                        & (Suppression.recipient == Shipment.recipient),
                    )
                    .where(Case.id == cid, Shipment.tenant == tenant)
                )
            ).one_or_none()
            if not result:
                raise LookupError()
            c, ship, f, suppressed_at, has_write = result
            messages = await s.scalars(
                select(Message).where(Message.case == cid).order_by(Message.id)
            )
            events = await s.execute(
                select(Audit, Case.event)
                .join(Case)
                .where(Case.shipment == ship.id)
                .order_by(Audit.id)
            )
            events = events.all()
            return dict(
                feedback=feedback_data(f),
                comment=vault.open(f.comment) if f else None,
                restart=any(a.step == "reconsent_requested" and ev == c.event for a, ev in events),
                timedOut=bool(
                    events
                    and events[-1][0].step == "silence_handoff"
                    and tenant.startswith("demo:")
                ),
                alias=operator_name(vault, c.owner) if c.owner else None,
                **overview(c, ship, actor),
                version=version(vault, c),
                blocked=suppressed_at is not None,
                deadline=c.deadline,
                reminder=c.reminder,
                question=c.question,
                hold=c.state in HELD_CASES or has_write,
                followup=c.state == "review",
                templates={k: say(c.language, k) for k in CODES},
                messages=[
                    {"at": m.at, "role": m.role, "text": vault.open(m.content), "route": m.route}
                    for m in messages
                ],
                events=[
                    {
                        "at": a.at,
                        "step": a.step,
                        "attempt": a.attempt,
                        "revision": a.revision,
                        "previous": event != c.event,
                    }
                    for a, event in events
                ],
            )

    @router.post("/cases/{cid}/messages")
    async def customer(request: Request, cid: str, data: Input, background: BackgroundTasks):
        db, vault, http = services()
        tenant, _ = auth(request, vault)
        async with db() as s:
            result = (
                await s.execute(
                    select(Case, Shipment.current_event, Message.id)
                    .join(Shipment, Case.shipment == Shipment.id)
                    .outerjoin(
                        Message,
                        (Message.case == Case.id) & (Message.client_id == str(data.client_id)),
                    )
                    .where(Case.id == cid, Shipment.tenant == tenant)
                )
            ).one_or_none()
            if not result:
                raise LookupError()
            c, event, seen = result
            if not is_stop(data.text):
                if seen:
                    return {"ok": True}
                if tenant.startswith("demo:") and c.turn_no >= 100:
                    raise HTTPException(429)
                if data.version != version(vault, c) or not data.text.strip() or c.event != event:
                    raise Conflict()
            stamp = (c.turn_no, c.revision, c.state, c.owner, c.reminded)
        await turn(
            db,
            vault,
            http,
            cid,
            data.text,
            stamp=stamp,
            client_id=str(data.client_id),
            background=background
            if data.acknowledge_early and not tenant.startswith("demo:")
            else None,
        )
        return {"ok": True}

    @router.post("/cases/{cid}/control")
    async def control(request: Request, cid: str, data: Command):
        db, vault, _ = services()
        tenant, actor = auth(request, vault)
        async with db.begin() as s:
            c, ship = await checked(s, tenant, cid)
            if (
                data.version != version(vault, c)
                or c.event != ship.current_event
                or await blocked(s, ship)
                or c.state
                not in (
                    "collecting",
                    "awaiting",
                    "review",
                    "pending",
                    "confirmed",
                    "cancelled",
                    "rejected",
                )
            ):
                raise Conflict()
            if data.action == "claim":
                if c.owner:
                    raise Conflict()
                c.owner = actor
                c.deadline = c.reminder = None
                if c.state in ("collecting", "awaiting", "review"):
                    c.proposal = None
                    c.revision += 1
                    c.state = "review"
            elif data.action == "transfer":
                if not c.owner or c.owner == actor or tenant.startswith("demo:"):
                    raise Conflict()
                c.owner = actor
            elif c.owner != actor:
                raise HTTPException(403)
            elif data.action == "handoff":
                c.owner = None
            elif await held(s, c) and not (
                c.state == "review" and data.action in ("send", "close")
            ):
                raise Conflict()
            elif data.action == "close":
                c.state = "closed"
                c.owner = None
            elif await paused_for(s, ship):
                raise Conflict()
            elif data.action == "send":
                if data.template not in CODES:
                    raise HTTPException(422)
                c.turn_no += 1
                save(s, vault, c, "operator", say(c.language, data.template))
            elif data.action == "release":
                c.owner = None
                c.turn_no += 1
                c.state = "collecting"
                c.question = c.reason
                c.clarifications = 0
                memory = vault.open(c.memory) if c.memory else {}
                c.memory = vault.seal({"city": memory.get("city")})
                schedule(c, datetime.now(IST))
                save(s, vault, c, "agent", greeting(c))
            if (
                data.action in ("claim", "transfer")
                and c.state == "review"
                and not await paused_for(s, ship)
            ):
                c.turn_no += 1
                save(
                    s,
                    vault,
                    c,
                    "operator",
                    say(c.language, "joined", {"alias": operator_name(vault, actor)}),
                )
                record(s, c, "support_joined")
            if data.action == "close":
                record(s, c, "closure_" + data.reason)
            record(s, c, "operator_" + data.action)
        return {"ok": True}

    @router.post("/pause")
    async def pause(request: Request, data: Pause):
        db, vault, _ = services()
        tenant, _ = auth(request, vault)
        async with db.begin() as s:
            row = await s.get(Tenant, tenant, with_for_update=True)
            if paused():
                raise Conflict()
            if row.paused != data.paused:
                row.paused = data.paused
                cases = await s.scalars(
                    select(Case)
                    .join(Shipment)
                    .where(
                        Shipment.tenant == tenant,
                        Case.state.in_(["awaiting", "review", "collecting", "pending"]),
                    )
                )
                for c in cases:
                    record(s, c, "outbound_paused" if data.paused else "outbound_resumed")
        return {"ok": True}

    @router.post("/retry")
    async def retry(request: Request):
        db, vault, http = services()
        tenant, _ = auth(request, vault)
        async with db() as s:
            if paused() or (await s.get(Tenant, tenant)).paused:
                raise Conflict()
            keys = (
                await s.scalars(
                    select(Write.key)
                    .join(Case)
                    .join(Shipment)
                    .where(
                        Shipment.tenant == tenant, Write.state.in_(ACTIVE), Write.due <= func.now()
                    )
                    .order_by(Write.due)
                    .limit(5)
                )
            ).all()
        worker = Dispatcher(db, vault, http)
        for key in keys:
            await worker.run(key)
        return {"checked": len(keys)}

    app.include_router(router)
    root = Path(__file__).resolve().parents[1] / "web" / "dist"
    if (root / "index.html").is_file() and (root / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=root / "assets"), name="assets")

        @app.get("/")
        @app.get("/chat")
        @app.get("/ops")
        async def ui():
            return FileResponse(root / "index.html")
