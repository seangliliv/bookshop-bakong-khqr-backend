# Bookshop Bakong KHQR backend

## Supabase PostgreSQL

Set `DATABASE_URL` in `.env` to your Supabase PostgreSQL connection string. Supabase pooler URLs should normally use the `postgresql+psycopg://` SQLAlchemy prefix. Do not commit `.env` or credentials.

Example only (replace with your own values):

```env
DATABASE_URL=postgresql+psycopg://postgres.PROJECT_REF:PASSWORD@REGION.pooler.supabase.com:6543/postgres
CORS_ORIGIN=http://localhost:3000
```

Run the API and migrations with Docker:

```bash
docker compose up --build api
```

The API will run migrations, seed the initial catalog on the first `/api/books` request, and expose Swagger at `http://localhost:8000/docs`.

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
