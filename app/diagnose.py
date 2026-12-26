"""Local-only connectivity checks. No shipment reads, TMS access or customer input."""

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from getpass import getpass
from pathlib import Path
from statistics import median

from dotenv import load_dotenv
from pydantic import ValidationError
from sqlalchemy import text

from . import extract
from .db import connect

SAMPLE = "I prefer cashless delivery"
ROUTES = {"groq": "small", "groq-large": "large", "gemini": "gemini"}


def gemini_hint(exc):
    # Map known provider diagnostics to fixed text. Never echo a raw error or key.
    raw = getattr(exc, "details", None)
    data = raw.get("error", raw) if isinstance(raw, dict) else {}
    if not isinstance(data, dict):
        data = {}
    reasons = [d.get("reason") for d in (data.get("details") or []) if isinstance(d, dict)]
    message = str(data.get("message", "") or getattr(exc, "message", "")).lower()
    if (
        "API_KEY_INVALID" in reasons
        or "api key not valid" in message
        or "api key expired" in message
    ):
        return "Gemini key invalid or expired. Check the active key in AI Studio and restart."
    if (
        any(str(reason).startswith("API_KEY_") for reason in reasons)
        or "SERVICE_DISABLED" in reasons
        or "blocked" in message
    ):
        return "Check key restrictions, project permissions and API enablement in AI Studio."
    if any(
        word in message
        for word in ("schema", "anyof", "generation_config", "generationconfig", "response_mime")
    ):
        return "Gemini rejected the request format. Run python -m app.diagnose gemini-basic."
    if "location" in message or "region" in message or "billing" in message:
        return "Check regional availability and project tier. Keep Gemini disabled until verified."
    if "model" in message and ("not found" in message or "not supported" in message):
        return "Check GEMINI_MODEL and available models in this AI Studio project."
    return None


def issue(exc):
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if isinstance(status, int):
        if status in (400, 403, 404) and (hint := gemini_hint(exc)):
            return f"HTTP {status}. {hint}"
        hint = {
            400: "Check the key, model support and JSON schema.",
            401: "Check the provider key in the root .env.",
            403: "Check project permissions and model access.",
            404: "Verify model availability for this project.",
            429: "Quota or rate limit reached. Wait before retesting.",
        }.get(status, "Check provider availability.")
        return f"HTTP {status}. {hint}"
    if isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.lower():
        return "Exceeded the runtime timeout. Check network and provider latency."
    if isinstance(exc, ValidationError):
        return "Response did not pass the extraction schema."
    return "Connection or SDK failure. Verify network access and dependencies."


async def probe(name):
    provider = "gemini" if name == "gemini-basic" else ROUTES[name]
    key = "GEMINI_API_KEY" if provider == "gemini" else "GROQ_API_KEY"
    if not os.getenv(key, "").strip():
        print(name, "SKIPPED. Missing", key)
        return False
    if provider == "gemini" and os.getenv("ALLOW_GEMINI_MASKED") != "true":
        print(name, "SKIPPED. ALLOW_GEMINI_MASKED is disabled.")
        return False
    payload = json.dumps({"language_hint": "en", "earlier": [], "latest": extract.mask(SAMPLE)})
    started = time.perf_counter()
    try:
        async with asyncio.timeout(4):
            if name == "gemini-basic":
                reply = await extract.gemini_request("Reply with the word OK.", basic=True)
                print(
                    name,
                    "PASS" if reply else "EMPTY",
                    "plain text",
                    round((time.perf_counter() - started) * 1000),
                    "ms",
                )
                return bool(reply)
            result = await extract.call(provider, payload)
    except Exception as exc:  # noqa: BLE001 - never print provider exceptions or credentials
        print(name, "FAIL.", issue(exc))
        return False
    elapsed = round((time.perf_counter() - started) * 1000)
    correct = (
        result.intent == "prepaid"
        and result.language == "en"
        and not result.ambiguous
        and result.slot is None
        and result.offset is None
    )
    print(name, "PASS" if correct else "MISMATCH", f"{elapsed} ms", "schema valid", result.intent)
    return correct


async def latency(url):
    engine, _ = connect(url)
    try:
        samples = []
        start = time.perf_counter()
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
            first = (time.perf_counter() - start) * 1000
            for _ in range(10):
                start = time.perf_counter()
                await conn.execute(text("SELECT 1"))
                samples.append((time.perf_counter() - start) * 1000)
        print(f"Connect + first SELECT {first:.1f} ms")
        print(f"10 warm SELECT 1 calls, median {median(samples):.1f} ms, max {max(samples):.1f} ms")
    finally:
        await engine.dispose()


async def run(target):
    if target in ("db", "db-compare"):
        try:
            if target == "db-compare":
                if not sys.stdin.isatty():
                    print("Use an interactive terminal for this hidden prompt.")
                    return False
                url = getpass("Paste the other project's session pooler URL (hidden): ").strip()
                url = url.replace("postgresql://", "postgresql+psycopg://", 1)
            else:
                url = os.environ["DATABASE_URL"]
            async with asyncio.timeout(35):
                await latency(url)
        except Exception:  # noqa: BLE001 - avoid printing sensitive connection URLs
            print("Database check failed. Verify the root DATABASE_URL, TLS and network.")
            return False
        return True
    if os.getenv("MODEL_ENABLED", "").lower() != "true":
        print("SKIPPED. Set MODEL_ENABLED=true before testing provider calls.")
        return False
    names = ROUTES if target == "models" else [target]
    results = [await probe(name) for name in names]
    return all(results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=["db", "db-compare", "models", "gemini-basic", *ROUTES])
    args = parser.parse_args()
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    logging.disable(logging.CRITICAL)
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    sys.exit(0 if asyncio.run(run(args.target)) else 1)
