# bookshop-bakong-khqr-backend

Phase 0 skeleton. FastAPI checks PostgreSQL on startup, runs Alembic, and serves a health route. The worker uses the same image, stays up, and does not call Bakong.

Copy `.env.example` to `.env` for later local values. Leave secrets out of git. Compose sets `DATABASE_URL` for the `api` and `worker` containers and starts Postgres with local trust authentication.

```bash
docker compose up db api
```

When the API is up:

```bash
curl -s http://localhost:8000/api/health
```

A live database returns `{"ok":true,"db":true}`.

Start the idle worker with the same image:

```bash
docker compose up db api worker
```
