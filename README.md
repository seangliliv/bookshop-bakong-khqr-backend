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

## Create a KHQR payment

Set `PAY_ID_CLIENT` to your `pay_id_client` value and `PAY_SECRET_KEY` to your `pay_secret_key` value in the backend `.env`. Set `STORE_CURRENCY` to the currency expected by your gateway (defaults to `USD`). Never expose the credentials to the frontend or commit `.env`. The gateway URL defaults to `https://pay.camksn.com`; override it with `PAY_GATEWAY_BASE_URL` only when your provider gives you another environment URL.

`POST /api/payments` accepts a method and book/quantity lines, for example `{"method":"khqr","items":[{"book_id":"the-gate","quantity":1}]}`. The API looks up current prices and stock in the database; it never trusts a client-supplied amount. It signs the exact JSON request body before posting it to `/v1/payments`. The gateway response is returned in `gateway` without assuming the provider's redirect/QR field names.

This currently creates a payment only. Do not treat a redirect or QR response as proof of payment: the gateway's callback signature or payment-status verification flow must be added before marking an order as paid. No callback URL is sent until the provider's callback contract is known.

Swagger UI is at `http://localhost:8000/docs`, ReDoc at `http://localhost:8000/redoc`, and the schema at `http://localhost:8000/openapi.json`. The local PostgreSQL service is available with the `local` profile; the default API configuration expects Supabase via `DATABASE_URL`.
