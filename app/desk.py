"""Same-origin review desk and customer simulator. No evaluator tenant enumeration."""

import base64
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

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.fernet import InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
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
_ENTRA_JWKS = {}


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


def jwt_part(value):
    padding_size = (-len(value)) % 4
    return base64.b64decode(value + "=" * padding_size, altchars=b"-_", validate=True)


async def entra_jwks(tenant_id, refresh=False):
    cached = _ENTRA_JWKS.get(tenant_id)
    now = time.monotonic()
    if not refresh and cached and cached[0] > now:
        return cached[1]
    if refresh and cached and cached[2] > now - 60:
        return cached[1]
    url = f"https://login.microsoftonline.com/{tenant_id}/discovery/v2.0/keys"
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.get(url)
            response.raise_for_status()
        payload = response.json()
        keys = payload.get("keys", []) if isinstance(payload, dict) else []
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(503, "Identity provider keys are unavailable.") from exc
    if not isinstance(keys, list) or not keys:
        raise HTTPException(503, "Identity provider keys are unavailable.")
    _ENTRA_JWKS[tenant_id] = (time.monotonic() + 3600, keys, time.monotonic())
    return keys


async def entra_identity(request):
    if os.getenv("AUTH_MODE", "token").lower() != "entra":
        return None
    tenant_id = os.getenv("ENTRA_TENANT_ID", "").lower()
    client_id = os.getenv("ENTRA_CLIENT_ID", "").lower()
    token = request.headers.get("x-ms-token-aad-id-token", "")
    if not tenant_id or not client_id or len(token) > 16384:
        return None
    try:
        encoded_header, encoded_claims, encoded_signature = token.split(".")
        header = json.loads(jwt_part(encoded_header))
        claims = json.loads(jwt_part(encoded_claims))
        signature = jwt_part(encoded_signature)
    except (ValueError, TypeError, UnicodeDecodeError):
        return None
    if (
        not isinstance(header, dict)
        or header.get("alg") != "RS256"
        or not isinstance(header.get("kid"), str)
        or not isinstance(claims, dict)
    ):
        return None
    audience = claims.get("aud")
    audiences = audience if isinstance(audience, list) else [audience]
    valid_audience = any(
        isinstance(value, str) and value.lower() == client_id for value in audiences
    )
    if (
        claims.get("tid") != tenant_id
        or claims.get("iss") != f"https://login.microsoftonline.com/{tenant_id}/v2.0"
        or not valid_audience
    ):
        return None
    keys = await entra_jwks(tenant_id)
    key = next(
        (item for item in keys if isinstance(item, dict) and item.get("kid") == header["kid"]),
        None,
    )
    if key is None:
        keys = await entra_jwks(tenant_id, refresh=True)
        key = next(
            (item for item in keys if isinstance(item, dict) and item.get("kid") == header["kid"]),
            None,
        )
    if (
        not isinstance(key, dict)
        or key.get("kty") != "RSA"
        or key.get("use") not in (None, "sig")
        or key.get("alg") not in (None, "RS256")
        or not isinstance(key.get("n"), str)
        or not isinstance(key.get("e"), str)
    ):
        return None
    try:
        public_key = rsa.RSAPublicNumbers(
            int.from_bytes(jwt_part(key["e"]), "big"),
            int.from_bytes(jwt_part(key["n"]), "big"),
        ).public_key()
        public_key.verify(
            signature,
            f"{encoded_header}.{encoded_claims}".encode("ascii"),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
    except (InvalidSignature, ValueError, TypeError, UnicodeEncodeError):
        return None
    now = time.time()
    not_before = claims.get("nbf")
    if (
        claims.get("tid") != tenant_id
        or claims.get("iss") != f"https://login.microsoftonline.com/{tenant_id}/v2.0"
        or not valid_audience
        or not isinstance(claims.get("exp"), (int, float))
        or claims["exp"] <= now
        or (not_before is not None and not isinstance(not_before, (int, float)))
        or (isinstance(not_before, (int, float)) and not_before > now + 120)
        or not isinstance(claims.get("oid"), str)
        or not claims["oid"]
    ):
        return None
    roles = claims.get("roles", [])
    if not isinstance(roles, list):
        roles = []
    return {
        "actor": "entra:" + claims["oid"],
        "roles": {role for role in roles if isinstance(role, str)},
    }


async def auth(request, vault):
    try:
        data = json.loads(vault.cipher.decrypt(request.cookies.get(COOKIE, "").encode(), ttl=TTL))
        tenant, actor = data["tenant"], data["actor"]
        if not tenant.startswith("demo:"):
            if os.getenv("AUTH_MODE", "token").lower() == "entra":
                identity = await entra_identity(request)
                if data.get("auth_mode") != "entra" or not identity or identity["actor"] != actor:
                    raise HTTPException(401)
            elif (
                data.get("auth_mode") == "entra"
                or not data.get("scope")
                or data["scope"] != scope(vault)
            ):
                raise HTTPException(401)
        request.state.entra_identity = (
            identity
            if not tenant.startswith("demo:") and data.get("auth_mode") == "entra"
            else None
        )
        return tenant, actor
    except (InvalidToken, KeyError, ValueError):
        raise HTTPException(401) from None


def require_role(request, required, tenant):
    if tenant.startswith("demo:"):
        return
    identity = getattr(request.state, "entra_identity", None)
    if not identity:
        if os.getenv("AUTH_MODE", "token").lower() == "entra":
            raise HTTPException(401)
        return
    roles = identity["roles"]
    allowed = {
        "reader": {"Desk.Reader", "Desk.Operator", "Desk.Admin"},
        "operator": {"Desk.Operator", "Desk.Admin"},
        "admin": {"Desk.Admin"},
    }[required]
    if not roles.intersection(allowed):
        raise HTTPException(403)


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


def access_level(request):
    identity = getattr(request.state, "entra_identity", None)
    if not identity:
        return "admin"
    roles = identity["roles"]
    if "Desk.Admin" in roles:
        return "admin"
    if "Desk.Operator" in roles:
        return "operator"
    return "reader"


def mount_desk(app, services):
    router = APIRouter(prefix="/api/desk", dependencies=[Depends(guard)])

    @router.get("/auth-mode")
    async def auth_mode():
        mode = "entra" if os.getenv("AUTH_MODE", "token").lower() == "entra" else "token"
        return {"mode": mode}

    @router.post("/session")
    async def session(request: Request, response: Response, login: Login):
        db, vault, http = services()
        if login.token:
            if os.getenv("AUTH_MODE", "token").lower() == "entra":
                raise HTTPException(403)
            if not scope(vault) or not secrets.compare_digest(
                login.token.get_secret_value().encode(), os.environ["OPS_ACCESS_TOKEN"].encode()
            ):
                raise HTTPException(403)
            tenant = (await TMS.register(db, vault, http, os.environ["POLL_TMS_KEY"])).tenant
            actor = uid()
            auth_mode = "token"
        else:
            try:
                existing_tenant, _ = await auth(request, vault)
                identity = await entra_identity(request)
                if not existing_tenant.startswith("demo:") or not identity:
                    return {"ok": True}
            except HTTPException:
                identity = await entra_identity(request)
            if identity:
                if not identity["roles"].intersection(
                    {"Desk.Reader", "Desk.Operator", "Desk.Admin"}
                ):
                    raise HTTPException(403)
                if not os.getenv("POLL_TMS_KEY"):
                    raise HTTPException(503)
                tenant = (await TMS.register(db, vault, http, os.environ["POLL_TMS_KEY"])).tenant
                actor = identity["actor"]
                auth_mode = "entra"
            else:
                if (
                    os.getenv("AUTH_MODE", "token").lower() == "entra"
                    and not os.getenv("DESK_DEMO", "true").lower() == "true"
                ):
                    raise HTTPException(401)
                if os.getenv("DESK_DEMO", "true").lower() != "true":
                    raise HTTPException(401)
                tenant = "demo:" + uid()
                actor = uid()
                auth_mode = "demo"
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
        token = vault.seal(
            {"tenant": tenant, "actor": actor, "scope": scope(vault), "auth_mode": auth_mode}
        ).decode()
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
        tenant, actor = await auth(request, vault)
        require_role(request, "reader", tenant)
        async with db() as s:
            return {**await snapshot(s, tenant, actor), "access": access_level(request)}

    @router.post("/open")
    async def opening(request: Request, data: OpenShipment):
        db, vault, http = services()
        tenant, _ = await auth(request, vault)
        require_role(request, "operator", tenant)
        if tenant.startswith("demo:"):
            raise HTTPException(403)
        cid, _ = await workflow.start(TMS(db, vault, http, tenant), data.awb)
        return {"id": cid}

    @router.post("/cases/{cid}/feedback", status_code=201)
    async def feedback(request: Request, cid: str, data: Rating):
        db, vault, _ = services()
        tenant, _ = await auth(request, vault)
        require_role(request, "operator", tenant)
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
        tenant, _ = await auth(request, vault)
        require_role(request, "operator", tenant)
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
        tenant, _ = await auth(request, vault)
        require_role(request, "reader", tenant)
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
        tenant, actor = await auth(request, vault)
        require_role(request, "reader", tenant)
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
        tenant, _ = await auth(request, vault)
        require_role(request, "operator", tenant)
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
        tenant, actor = await auth(request, vault)
        require_role(request, "operator", tenant)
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
        tenant, _ = await auth(request, vault)
        require_role(request, "admin", tenant)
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
        tenant, _ = await auth(request, vault)
        require_role(request, "admin", tenant)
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
