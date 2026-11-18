from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from app.db import check_db, run_migrations


@asynccontextmanager
async def lifespan(_app: FastAPI):
    run_migrations()
    yield


app = FastAPI(lifespan=lifespan)


@app.get("/api/health")
def health():
    try:
        check_db()
    except Exception:
        return JSONResponse(status_code=503, content={"ok": False, "db": False})
    return {"ok": True, "db": True}
