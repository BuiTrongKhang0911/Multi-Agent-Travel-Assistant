"""PostgreSQL connection pool for the API and background travel jobs."""
import os
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy import URL, create_engine

ROOT = Path(__file__).resolve().parents[2]


def database_url():
    settings = {**dotenv_values(ROOT / ".env"), **dotenv_values(ROOT / "backend/.env"), **os.environ}
    url = settings.get("DATABASE_URL")
    if url:
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    if not settings.get("POSTGRES_PASSWORD"):
        raise RuntimeError("Set POSTGRES_PASSWORD or DATABASE_URL before starting the API")
    return URL.create("postgresql+psycopg", username="travel_assistant",
                      password=settings["POSTGRES_PASSWORD"], host="127.0.0.1",
                      port=int(settings.get("POSTGRES_PORT", 5433)), database="travel_assistant")


def create_pool(**kwargs):
    return create_engine(database_url(), pool_pre_ping=True, hide_parameters=True, **kwargs)
