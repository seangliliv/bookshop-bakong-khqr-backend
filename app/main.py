from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.db import check_db, run_migrations


class HealthOk(BaseModel):
    ok: Literal[True]
    db: Literal[True]


class HealthUnavailable(BaseModel):
    ok: Literal[False]
    db: Literal[False]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    run_migrations()
    yield


app = FastAPI(
    title="Bookshop Bakong KHQR",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    lifespan=lifespan,
)


@app.get(
    "/api/health",
    summary="Check API and database",
    description="Runs SELECT 1 against PostgreSQL. Does not call Bakong.",
    response_model=HealthOk,
    responses={
        200: {
            "model": HealthOk,
            "description": "Postgres answered SELECT 1. ok and db are true.",
        },
        503: {
            "model": HealthUnavailable,
            "description": "Postgres is unreachable. ok and db are false.",
        },
    },
)
def health():
    try:
        check_db()
    except Exception:
        return JSONResponse(
            status_code=503,
            content={"ok": False, "db": False},
        )
    return {"ok": True, "db": True}
