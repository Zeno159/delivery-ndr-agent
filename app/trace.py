"""Read-only desk diagnostics scoped to the configured sandbox. Never load message bodies."""

from sqlalchemy import select, text

from .db import Audit, Case, Message, Shipment, Suppression, Tenant, Write
from .workflow import IST


def clock(at):
    return at.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


async def inspect(db, tenant, awb=None):
    async with db.begin() as s:
        await s.execute(text("SET TRANSACTION READ ONLY"))
        cases = (
            select(
                Case.id,
                Shipment.awb,
                Case.failed_at,
                Case.reason,
                Case.state,
                Case.language,
                Case.owner.is_not(None),
                Case.event == Shipment.current_event,
                Tenant.paused,
                Suppression.at.is_not(None),
            )
            .join(Shipment, Case.shipment == Shipment.id)
            .join(Tenant, Shipment.tenant == Tenant.id)
            .outerjoin(
                Suppression,
                (Suppression.tenant == Shipment.tenant)
                & (Suppression.recipient == Shipment.recipient),
            )
            .where(Shipment.tenant == tenant)
            .order_by(Case.failed_at.desc())
        )
        if not awb:
            print(
                "Latest 20 reports imported into this database, IST. Import may still be in progress."
            )
            for _, number, failed, reason, state, *_ in await s.execute(cases.limit(20)):
                print(clock(failed), number, reason, state)
            return
        rows = (await s.execute(cases.where(Shipment.awb == awb))).all()
        if not rows:
            print(
                "No local case for this AWB in this tenant. Check the active database, tenant and import."
            )
            return
        for i, (
            cid,
            _,
            failed,
            reason,
            state,
            lang,
            owned,
            current,
            paused,
            suppressed,
        ) in enumerate(rows, 1):
            print(f"Case {i} IST", clock(failed), reason, state, lang)
            print(
                f"current={bool(current)} operator={owned} tenant_paused={paused} suppressed={suppressed}"
            )
            for at, step, revision, attempt in await s.execute(
                select(Audit.at, Audit.step, Audit.revision, Audit.attempt)
                .where(Audit.case == cid)
                .order_by(Audit.id)
            ):
                print(clock(at), step, f"revision={revision} attempt={attempt}")
            for turn, role, route, at in await s.execute(
                select(Message.turn, Message.role, Message.route, Message.at)
                .where(Message.case == cid)
                .order_by(Message.id)
            ):
                print(clock(at), f"turn={turn}", role, route)
            for revision, action, status, tries, failures, evidence in await s.execute(
                select(
                    Write.revision,
                    Write.action,
                    Write.state,
                    Write.tries,
                    Write.failures,
                    Write.evidence,
                )
                .where(Write.case == cid)
                .order_by(Write.revision)
            ):
                print(
                    f"write revision={revision}",
                    action,
                    status,
                    f"tries={tries} failures={failures}",
                    evidence or "no_receipt",
                )
