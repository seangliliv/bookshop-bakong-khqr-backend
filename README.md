# Bookshop Bakong KHQR backend

A FastAPI backend for the Bookshop catalog, cart, and KHQR payment creation flow.

## 1. Prerequisites

- Docker Desktop
- A PostgreSQL database (Supabase or local Docker PostgreSQL)
- Bakong gateway credentials, if you want to create payments

## 2. Configure the environment

Create a `.env` file in this directory.

### Option A: Supabase PostgreSQL

```env
DATABASE_URL=postgresql+psycopg://postgres.PROJECT_REF:PASSWORD@REGION.pooler.supabase.com:6543/postgres
CORS_ORIGIN=http://localhost:3000

PAY_ID_CLIENT=your_pay_id_client
PAY_SECRET_KEY=your_pay_secret_key
STORE_CURRENCY=USD
PAY_GATEWAY_BASE_URL=https://pay.camksn.com

FRONTEND_BASE_URL=http://localhost:3000
AUTH_COOKIE_SECURE=false
SMTP_HOST=your-smtp-host
SMTP_PORT=587
SMTP_USERNAME=your-smtp-username
SMTP_PASSWORD=your-smtp-password
SMTP_FROM=Bookshop <no-reply@example.com>
SMTP_STARTTLS=true
```

For Supabase pooler connections, use the `postgresql+psycopg://` SQLAlchemy prefix.
Set `AUTH_COOKIE_SECURE=true` in production. The `false` value above is only for
local HTTP development. SMTP credentials must be stored as deployment secrets,
not committed to the repository.

### Option B: Local PostgreSQL

```env
DATABASE_URL=postgresql+psycopg://bookshop@db:5432/bookshop
CORS_ORIGIN=http://localhost:3000
```

`CORS_ORIGIN` may contain multiple origins separated by commas.

Do not commit `.env` or expose payment credentials to the frontend.

## 3. Start the backend

### Supabase

```bash
docker compose up --build api
```

### Local PostgreSQL

```bash
docker compose --profile local up --build db api
```

The API is available at:

- Swagger UI: http://localhost:8000/docs
- ReDoc: http://localhost:8000/redoc
- OpenAPI schema: http://localhost:8000/openapi.json
- Health check: http://localhost:8000/api/health

Startup migrations run automatically. The initial catalog is added to the database the first time `GET /api/books` is requested.

## 4. Environment variables

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `DATABASE_URL` | Yes | None | SQLAlchemy PostgreSQL connection string |
| `CORS_ORIGIN` | No | `http://localhost:3000` | Allowed frontend origin(s), separated by commas |
| `PAY_ID_CLIENT` | For payments | None | Bakong gateway client ID |
| `PAY_SECRET_KEY` | For payments | None | Bakong gateway signing secret |
| `STORE_CURRENCY` | No | `USD` | Three-letter currency code sent to the gateway |
| `PAY_GATEWAY_BASE_URL` | No | `https://pay.camksn.com` | Gateway base URL |
| `FRONTEND_BASE_URL` | Required for registration | None | Frontend origin used in email verification links |
| `AUTH_COOKIE_NAME` | No | `bookshop_session` | Name of the customer session cookie |
| `AUTH_COOKIE_SECURE` | No | `true` | Require HTTPS for the session cookie; use `false` only for local HTTP |
| `AUTH_COOKIE_SAMESITE` | No | `lax` | Cookie SameSite policy (`lax`, `strict`, or `none`) |
| `AUTH_SESSION_TTL_SECONDS` | No | `604800` | Customer session lifetime, up to 90 days |
| `EMAIL_VERIFICATION_TTL_SECONDS` | No | `86400` | Verification-link lifetime, up to 7 days |
| `SMTP_HOST` | Required for registration | None | SMTP server hostname |
| `SMTP_PORT` | No | `587` | SMTP server port |
| `SMTP_USERNAME` / `SMTP_PASSWORD` | No | None | SMTP credentials; configure both or neither |
| `SMTP_FROM` | Required for registration | None | Sender address for verification email |
| `SMTP_USE_SSL` | No | `false` | Use implicit SMTP TLS instead of STARTTLS |
| `SMTP_STARTTLS` | No | `true` | Require STARTTLS when implicit TLS is not used |

## 5. API overview

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Check API and database status |
| `GET` | `/api/books` | List books |
| `GET` | `/api/books/{book_id}` | Get one book |
| `GET` | `/api/categories` | List departments and book counts |
| `POST` | `/api/auth/register` | Register a customer and send email verification |
| `POST` | `/api/auth/verification-email` | Resend an email verification link |
| `POST` | `/api/auth/verify-email` | Verify an email using its one-time token |
| `POST` | `/api/auth/login` | Sign in and set an HttpOnly session cookie |
| `POST` | `/api/auth/logout` | Revoke the current session |
| `GET` | `/api/auth/me` | Return the signed-in customer |
| `GET` | `/api/cart` | Read cart lines |
| `PUT` | `/api/cart/{book_id}` | Add or update a cart line |
| `DELETE` | `/api/cart/{book_id}` | Remove a cart line |
| `POST` | `/api/payments` | Create a KHQR payment |

Cart operations require an `X-Cart-Session` header.
Registration requires an SMTP configuration and a frontend verification route at
`/verify-email` that submits the received token to `/api/auth/verify-email`.
Login is allowed only after email verification. Payment creation requires a
verified customer session. The session cookie is HttpOnly; the frontend must send
requests with credentials enabled. Configure rate limiting for registration,
verification-email, and login routes at the production edge.
Cookie-authenticated state-changing requests must include an `Origin` matching
one of the configured `CORS_ORIGIN` values.

## 6. Create a KHQR payment

Send the book IDs and quantities to the API:

```json
{
  "method": "khqr",
  "items": [
    {
      "book_id": "the-gate",
      "quantity": 1
    }
  ]
}
```

Example request:

```bash
curl -c cookies.txt -X POST http://localhost:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"reader@example.com","password":"your-password"}'

curl -b cookies.txt -X POST http://localhost:8000/api/payments \
  -H "Origin: http://localhost:3000" \
  -H "Content-Type: application/json" \
  -d '{"method":"khqr","items":[{"book_id":"the-gate","quantity":1}]}'
```

The backend:

1. Loads the current price and stock from PostgreSQL.
2. Calculates the total in the backend.
3. Signs the exact JSON request body.
4. Sends the request to `/v1/payments` on the gateway.
5. Returns the gateway response under `gateway`.

A successful gateway response does not prove that payment has been completed. Callback signature verification or another payment-status verification flow must be implemented before an order is marked paid.

## 7. Optional worker service

The Docker Compose file includes an idle worker:

```bash
docker compose up --build api worker
```

The current worker does not call the payment gateway. It may be omitted because the API starts and processes payment requests by itself.

## 8. Stop the services

```bash
docker compose down
```

## 9. Run tests

```bash
python -m unittest discover -s tests -v
```
