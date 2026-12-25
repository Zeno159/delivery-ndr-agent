"""Server-owned controls. Every outbound and dispatch path checks current permissions."""

import json
import os
from datetime import timedelta
from pathlib import Path

from .copybook import LANGS, say
from .db import Message, Tenant

BUSINESS = {"reattempt", "address", "payment-mode", "rto"}


def paused():
    return os.getenv("OUTBOUND_PAUSED", "false").lower() == "true"


async def paused_for(s, ship):
    guard = s.info.get("guard")
    if guard and guard[:2] == (s.get_transaction(), ship.id):
        return paused() or guard[2]
    return paused() or (await s.get(Tenant, ship.tenant)).paused


def policy(brand):
    path = os.getenv("BRAND_CONFIG")
    if not path:
        return {}
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    return config.get(brand, config.get("*", {"actions": []}))


def allows(brand, action):
    return action in BUSINESS and action in policy(brand).get("actions", BUSINESS)


def locale(brand, requested):
    langs = [l for l in policy(brand).get("languages", LANGS) if l in LANGS]
    if requested in langs:
        return requested
    return langs[0] if langs else "en"


def schedule(case, now):
    pilot = os.getenv("TIMER_PROFILE", "demo") == "pilot"
    case.reminder = None if case.reminded else now + timedelta(minutes=30 if pilot else 10)
    total = (30 if pilot else 5) if case.reminded else (60 if pilot else 15)
    case.deadline = now + timedelta(minutes=total)


def save(s, vault, c, role, text, route="local", client_id=None):
    s.add(
        Message(
            case=c.id,
            turn=c.turn_no,
            role=role,
            client_id=client_id,
            content=vault.seal(text),
            route=route,
        )
    )


def greeting(c):
    text = say(c.language, c.reason)
    if policy(c.brand).get("tone") == "formal":
        text = {"en": "Hello. ", "hi": "नमस्ते। ", "hinglish": "Namaste. ", "ta": "வணக்கம். "}[
            c.language
        ] + text
    return say(c.language, "intro") + " " + text
