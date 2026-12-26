"""Single network boundary. GETs may retry here. Only the outbox may repeat a POST."""

import asyncio
import math
import random
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import quote

import httpx
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from .db import Reservation, Tenant, canonical

BASE = "https://d2fx6o52qv8n2b.cloudfront.net/v1/"
ACTIONS = {"reattempt", "address", "payment-mode", "rto", "opt-out"}


class Unavailable(Exception):
    def __init__(self, delay=1, reason="invalid or unavailable response"):
        self.delay = delay
        self.reason = reason
        super().__init__("TMS unavailable")


class Rejected(Exception):
    def __init__(self, status):
        self.status = status
        super().__init__("TMS rejected request")


def retry_after(raw):
    try:
        return max(1, int(raw))
    except (ValueError, TypeError):
        try:
            return max(
                1, math.ceil((parsedate_to_datetime(raw) - datetime.now(UTC)).total_seconds())
            )
        except (ValueError, TypeError, OverflowError):
            return 60


class TMS:
    def __init__(self, db, vault, http, tenant):
        self.db, self.vault, self.http, self.tenant = db, vault, http, tenant

    @classmethod
    async def register(cls, db, vault, http, key):
        tenant = vault.digest("tenant", key)
        async with db.begin() as s:
            await s.execute(
                insert(Tenant)
                .values(id=tenant, credential=vault.seal(key))
                .on_conflict_do_nothing()
            )
        return cls(db, vault, http, tenant)

    async def reserve(self, scan):
        # A row lock serializes reservations across all processes using the same key.
        async with self.db.begin() as s:
            row = await s.get(Tenant, self.tenant, with_for_update=True)
            now = await s.scalar(select(func.clock_timestamp()))
            if row.cooldown and row.cooldown > now:
                raise Unavailable(math.ceil((row.cooldown - now).total_seconds()), "quota cooldown")
            if row.probe_after:
                if row.probe_after > now:
                    raise Unavailable(
                        math.ceil((row.probe_after - now).total_seconds()), "circuit open"
                    )
                # Claim a single half-open probe. Expiry also recovers a crashed probe.
                row.probe_after = now + timedelta(seconds=30)
            # PostgreSQL data-modifying CTEs share a statement snapshot. Filter
            # stale rows explicitly while pruning them in the same round trip.
            cutoff = now - timedelta(seconds=60)
            prune = (
                delete(Reservation)
                .where(Reservation.tenant == self.tenant, Reservation.at <= cutoff)
                .cte("prune")
            )
            recent = (
                await s.execute(
                    select(Reservation.at, Reservation.scan)
                    .where(Reservation.tenant == self.tenant, Reservation.at > cutoff)
                    .add_cte(prune)
                    .order_by(Reservation.at)
                )
            ).all()
            scans = [r for r in recent if r.scan]
            if len(recent) >= 30 or (scan and len(scans) >= 10):
                oldest = recent[0] if len(recent) >= 30 else scans[0]
                raise Unavailable(
                    max(1, math.ceil(60 - (now - oldest.at).total_seconds())), "local rate limit"
                )
            s.add(Reservation(tenant=self.tenant, at=now, scan=scan))
            return self.vault.open(row.credential)

    async def health(self, healthy):
        async with self.db.begin() as s:
            if healthy:
                await s.execute(
                    update(Tenant)
                    .where(
                        Tenant.id == self.tenant,
                        or_(Tenant.transient_errors != 0, Tenant.probe_after.is_not(None)),
                    )
                    .values(transient_errors=0, probe_after=None)
                )
                return
            row = await s.get(Tenant, self.tenant, with_for_update=True)
            row.transient_errors += 1
            if row.transient_errors >= 5:
                row.probe_after = await s.scalar(select(func.clock_timestamp())) + timedelta(
                    seconds=30
                )

    async def request(self, path, *, params=None, scan=False, key=None, body=None, reserved=None):
        if self.tenant.startswith("demo:"):
            from .demo import simulate

            return await simulate(self, path, params, key, body)
        credential = reserved or await self.reserve(scan)
        headers = {"Authorization": "Bearer " + credential}
        if key:
            headers.update({"Idempotency-Key": key, "Content-Type": "application/json"})
        try:
            async with asyncio.timeout(12):
                response = await self.http.request(
                    "POST" if key else "GET",
                    BASE + path,
                    headers=headers,
                    params=params,
                    content=canonical(body) if key else None,
                    follow_redirects=False,
                    timeout=10,
                )
        except (httpx.TransportError, TimeoutError):
            await self.health(False)
            raise Unavailable(reason="network error or timeout") from None
        status = response.status_code
        if status == 429:
            wait = retry_after(response.headers.get("Retry-After"))
            async with self.db.begin() as s:
                t = await s.get(Tenant, self.tenant, with_for_update=True)
                until = await s.scalar(select(func.clock_timestamp())) + timedelta(seconds=wait)
                t.cooldown = max(t.cooldown or until, until)
            raise Unavailable(wait, "HTTP 429")
        if status >= 500 or status in (408, 409, 425) or 300 <= status < 400:
            await self.health(False)
            raise Unavailable(reason=f"HTTP {status}")
        await self.health(True)
        if status >= 400:
            raise Rejected(status)
        try:
            value = response.json()
        except ValueError:
            raise Unavailable() from None
        if not isinstance(value, dict) or "error" in value:
            raise Unavailable()
        return value

    async def get(self, path, params=None, scan=False):
        for i in range(3):
            try:
                return await self.request(path, params=params, scan=scan)
            except Unavailable as e:
                if i == 2 or e.delay > 1:
                    raise
                await asyncio.sleep(e.delay + random.uniform(0, 0.5 * 2**i))

    async def page(self, page):
        result = await self.get("ndr", {"status": "open", "page": page, "per_page": 50}, True)
        nxt = result.get("next_page")
        if (
            result.get("page") != page
            or not isinstance(result.get("data"), list)
            or "next_page" not in result
            or (nxt is not None and (type(nxt) != int or nxt <= page))
        ):
            raise Unavailable()
        return result["data"], nxt

    async def latest(self, awb):
        result = await self.get("ndr", {"awb": awb})
        if not isinstance(result.get("data"), list) or result.get("next_page") is not None:
            raise Unavailable()
        rows = [r for r in result["data"] if r.get("awb") == awb and r.get("status") == "open"]
        if not rows:
            return None
        try:
            return max(rows, key=lambda r: datetime.fromisoformat(r["attempted_at"]))
        except (KeyError, ValueError, TypeError):
            raise Unavailable() from None

    async def shipment(self, awb):
        obj = await self.get("shipments/" + quote(awb, safe=""))
        if obj.get("awb") != awb or not isinstance(obj.get("timeline"), list):
            raise Unavailable()
        return obj

    async def serviceable(self, pin):
        obj = await self.get("pincodes/" + quote(pin, safe=""))
        if str(obj.get("pincode")) != pin or type(obj.get("serviceable")) is not bool:
            raise Unavailable()
        return obj["serviceable"]

    async def send(self, awb, action, key, body, reserved):
        if action not in ACTIONS or not key:
            raise ValueError("unsupported mutation")
        return await self.request(
            "shipments/" + quote(awb, safe="") + "/" + action, key=key, body=body, reserved=reserved
        )
