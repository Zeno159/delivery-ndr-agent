"""Use the selector loop required by async Psycopg on Windows 11."""

import asyncio
import sys

import uvicorn

from .main import create_app

if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    server = uvicorn.Server(
        uvicorn.Config(create_app(), host="127.0.0.1", port=8000, access_log=False)
    )
    asyncio.run(server.serve())
