import os

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import create_engine, pool

from app.db import Base

load_dotenv()
url = os.getenv("MIGRATION_DATABASE_URL") or os.environ["DATABASE_URL"]
with create_engine(url, poolclass=pool.NullPool, hide_parameters=True).connect() as connection:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()
