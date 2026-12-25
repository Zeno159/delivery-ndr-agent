"""HTTP entry points for the conversation workflow and scheduled recovery."""

import asyncio
import logging
import os
import re
import secrets
from contextlib import asynccontextmanager

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import text

from .chat import timers, turn
from .db import Vault, connect
from .demo import expire
from .desk import mount_desk
from .feedback import process
from .outbox import Dispatcher
from .tms import TMS, Rejected, Unavailable
from .workflow import Conflict, poll_page, start


class Start(BaseModel):
    awb: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    tms_api_key: SecretStr = Field(min_length=1, max_length=512)


class Turn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


def messages(*values):
    return {"messages": [{"text": v} for v in values]}


def create_app(*, db=None, vault=None, http=None, enabled=None):
    load_dotenv()
    for name in ("httpx", "httpcore", "uvicorn.access"):
        logging.getLogger(name).disabled = True

    async def run_batch():
        worker = Dispatcher(db, vault, http)
        count = 0
        polled = False
        try:
            async with asyncio.timeout(25):
                await expire(db)
                await timers(db, vault, http)
                for _ in range(10):
                    if not await worker.run():
                        break
                    count += 1
                await process(db, vault)
                # Import events only. No historical contact or evaluator-key scans.
                if poll_key := os.getenv("POLL_TMS_KEY"):
                    client = await TMS.register(db, vault, http, poll_key)
                    await poll_page(client)
                    polled = True
        except TimeoutError:
            pass
        return {"processed": count, "polled": polled}

    async def recover():
        while True:
            try:
                await run_batch()
            except Exception as exc:  # noqa: BLE001 - isolate failed wakes
                logging.getLogger("ndr").error("recovery_failed type=%s", type(exc).__name__)
            if os.getenv("LOCAL_WORKER", "false").lower() != "true":
                return
            await asyncio.sleep(30)

    @asynccontextmanager
    async def lifespan(app):
        nonlocal db, vault, http
        engine = None
        if db is None:
            engine, db = connect(os.environ["DATABASE_URL"])
            vault = Vault(os.environ["CREDENTIAL_KEY"])
            http = httpx.AsyncClient()
        task = asyncio.create_task(recover())
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if engine:
                await http.aclose()
                await engine.dispose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/index.html")
    async def old_index():
        from fastapi.responses import RedirectResponse

        return RedirectResponse("/", status_code=308)

    @app.middleware("http")
    async def secure(request, call_next):
        try:
            import time

            started = time.monotonic()
            response = await call_next(request)
            response.headers["Server-Timing"] = f"app;dur={(time.monotonic() - started) * 1000:.1f}"
        except Exception as exc:  # noqa: BLE001 - prevent raw request data in error telemetry
            logging.getLogger("ndr").error("request_failed type=%s", type(exc).__name__)
            response = JSONResponse({"detail": "Service unavailable"}, 503)
        if (
            response.status_code >= 400
            and "text/html" in request.headers.get("accept", "")
            and not request.url.path.startswith(("/api/", "/internal/", "/health/"))
        ):
            from fastapi.responses import HTMLResponse

            code = response.status_code
            label = {404: "Page not found", 405: "Method unavailable", 403: "Access denied"}.get(
                code, "Service unavailable" if code >= 500 else "Request failed"
            )
            response = HTMLResponse(
                f"""<!doctype html><meta name="viewport" content="width=device-width"><title>{code} · Dellivery</title>
            <body style="margin:12vh 10vw;background:#f4f6f4;color:#122e30;font:18px system-ui"><b>Dellivery / Operations</b><h1>{code} · {label}</h1><p>Check the address or return to your shipments.</p><a style="color:#00685b" href="/">Open the rescue queue</a></body>""",
                status_code=code,
            )
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
        )
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(RequestValidationError)
    @app.exception_handler(Rejected)
    @app.exception_handler(Conflict)
    @app.exception_handler(LookupError)
    @app.exception_handler(Unavailable)
    async def failure(request, exc):
        code = 503
        if isinstance(exc, RequestValidationError):
            code = 422
        if isinstance(exc, Rejected):
            code = exc.status
        if isinstance(exc, Conflict):
            code = 409
        if isinstance(exc, LookupError):
            code = 404
        if isinstance(exc, Unavailable):
            return JSONResponse(
                {"detail": "TMS unavailable"}, code, headers={"Retry-After": str(exc.delay)}
            )
        return JSONResponse({"detail": "Request could not be completed"}, code)

    @app.get("/health/live")
    async def live():
        return {"ok": True}

    @app.get("/health/ready")
    async def ready():
        async with db() as s:
            await s.execute(text("SELECT 1 FROM outbox, feedback LIMIT 0"))
        return {"ok": True}

    @app.post("/internal/jobs/run-due")
    async def run_due(authorization: str = Header(default="")):
        secret = os.getenv("JOB_SECRET")
        if not secret or not secrets.compare_digest(authorization, "Bearer " + secret):
            raise HTTPException(403)
        return await run_batch()

    if enabled is None:
        enabled = os.getenv("EVAL_ENABLED", "false").lower() == "true"
    if enabled:

        @app.post("/api/eval/conversations")
        async def opening(data: Start):
            key = data.tms_api_key.get_secret_value()
            if not re.fullmatch(r"[!-~]+", key):
                raise HTTPException(422)
            tms = await TMS.register(db, vault, http, key)
            cid, values = await start(tms, data.awb)
            return {"conversation_id": cid, **messages(*values)}

        @app.post("/api/eval/conversations/{id}/messages")
        async def reply(id: str, data: Turn):
            return await turn(db, vault, http, id, data.text)

    mount_desk(app, lambda: (db, vault, http))
    return app
