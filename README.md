# bookshop-bakong-khqr-backend setup postmain , api , for document use swagger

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

Swagger UI is at `http://localhost:8000/docs`, ReDoc at `http://localhost:8000/redoc`, and the schema at `http://localhost:8000/openapi.json`.

Import `postman/bookshop.postman_collection.json` and `postman/local.postman_environment.json`. The environment has one value, `baseUrl` = `http://localhost:8000`. Blank variable names are in `.env.example`. The order and payment state machine is in the project design notes.

Start the idle worker with the same image:

```bash
docker compose up db api worker
```
