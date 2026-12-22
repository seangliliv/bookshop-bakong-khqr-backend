# Bookshop Bakong KHQR backend

A FastAPI backend for the Bookshop catalog, cart, customer accounts, and order checkout.

## 1. Prerequisites

- Docker Desktop
- A PostgreSQL database (Supabase or local Docker PostgreSQL)
- Bakong gateway credentials, if you want to create payments

## 2. Configure the environment

Create a `.env` file in this directory.

### Option A: Supabase PostgreSQL

```env
DATABASE_URL=postgresql
CORS_ORIGIN=http://localhost:3000

PAY_ID_CLIENT=your_pay_id_client
PAY_SECRET_KEY=your_pay_secret_key
STORE_CURRENCY=KHR
PAY_GATEWAY_BASE_URL=https://pay.camksn.com
ORDER_HOLD_SECONDS=900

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
DATABASE_URL=postgresql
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
| `STORE_CURRENCY` | No | `KHR` | Three-letter currency code sent to the gateway |
| `PAY_GATEWAY_BASE_URL` | No | `https://pay.camksn.com` | Gateway base URL |
| `ORDER_HOLD_SECONDS` | No | `900` | Inventory reservation duration for pending orders (60–86400 seconds) |
| `FRONTEND_BASE_URL` | Required for registration | None | Frontend origin used in email verification links |
| `AUTH_COOKIE_NAME` | No | `bookshop_session` | Name of the customer session cookie |
| `AUTH_COOKIE_SECURE` | No | `true` | Require HTTPS for the session cookie; use `false` only for local HTTP |
| `AUTH_COOKIE_SAMESITE` | No | `lax` | Cookie SameSite policy (`lax`, `strict`, or `none`) |
| `AUTH_SESSION_TTL_SECONDS` | No | `604800` | Customer session lifetime, up to 90 days |
| `EMAIL_VERIFICATION_TTL_SECONDS` | No | `86400` | Verification-link lifetime, up to 7 days |
| `PASSWORD_RESET_TTL_SECONDS` | No | `3600` | Password-reset link lifetime, up to 7 days |
| `TELEGRAM_BOT_TOKEN` | Required for Telegram auth | None | Telegram bot token used to verify Login Widget payloads |
| `TELEGRAM_AUTH_MAX_AGE_SECONDS` | No | `86400` | Maximum accepted Telegram Login Widget age |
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
| `GET` | `/api/books` | List books; optional `department` and `category` filters |
| `GET` | `/api/books/{book_id}` | Get one book |
| `GET` | `/api/categories` | List departments and book counts |
| `POST` | `/api/auth/register` | Register a customer and send email verification |
| `POST` | `/api/auth/verification-email` | Resend an email verification link |
| `POST` | `/api/auth/verify-email` | Verify an email using its one-time token |
| `POST` | `/api/auth/forgot-password` | Request a password reset email |
| `POST` | `/api/auth/reset-password` | Reset a password using its one-time token |
| `POST` | `/api/auth/login` | Sign in and set an HttpOnly session cookie |
| `POST` | `/api/auth/telegram/link` | Link Telegram Login Widget data to the signed-in account |
| `POST` | `/api/auth/telegram/unlink` | Remove Telegram from the signed-in account |
| `POST` | `/api/auth/telegram/login` | Sign in using a Telegram account linked to a verified account |
| `POST` | `/api/auth/logout` | Revoke the current session |
| `GET` | `/api/auth/me` | Return the signed-in customer |
| `POST` | `/api/orders` | Create an order and reserve available stock |
| `GET` | `/api/orders` | List the signed-in customer's orders |
| `GET` | `/api/orders/{order_id}` | Get one of the signed-in customer's orders |
| `POST` | `/api/orders/{order_id}/cancel` | Cancel a pending order without a payment request |
| `POST` | `/api/orders/{order_id}/payment` | Create or retrieve the order's KHQR payment request |
| `GET` | `/api/cart` | Read cart lines |
| `PUT` | `/api/cart/{book_id}` | Add or update a cart line |
| `DELETE` | `/api/cart/{book_id}` | Remove a cart line |

Cart operations require an `X-Cart-Session` header.
Registration requires an SMTP configuration and a frontend verification route at
`/verify-email` that submits the received token to `/api/auth/verify-email`.
Login is allowed only after email verification. Order creation and payment
requests require a verified customer session. The session cookie is HttpOnly;
the frontend must send requests with credentials enabled. Configure rate
limiting for registration, verification-email, login, and checkout routes at
the production edge.
Cookie-authenticated state-changing requests must include an `Origin` matching
one of the configured `CORS_ORIGIN` values.

Book prices are stored in KHR. The checkout migration converts the existing USD
catalog values at the agreed fixed rate of 4,000 KHR per USD and initializes all
stock counts to zero. Set accurate `stock_quantity` values before enabling
checkout. New orders reserve the requested quantities for 15 minutes by default;
set `ORDER_HOLD_SECONDS` to match or exceed the provider's KHQR validity period
before launch.
Delivery is Phnom Penh only; orders with a subtotal of 100,000 KHR or less have
a 6,000 KHR delivery fee, and orders above 100,000 KHR have free delivery.

## 6. Create an order and request KHQR

Create the order first; the backend calculates prices, delivery, and totals.
Do not send client-calculated totals:

```json
{
  "items": [
    {
      "book_id": "the-gate",
      "quantity": 1
    }
  ],
  "recipient_name": "Reader",
  "recipient_phone": "+855 12345678",
  "delivery_city": "Phnom Penh",
  "delivery_district": "Doun Penh",
  "delivery_commune": "Chakto Mukh",
  "delivery_address": "Street 1"
}
```

Example request:

```bash
curl -c cookies.txt -X POST http://localhost:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"reader@example.com","password":"your-password"}'

curl -b cookies.txt -X POST http://localhost:8000/api/orders \
  -H "Origin: http://localhost:3000" \
  -H "Content-Type: application/json" \
  -d '{"items":[{"book_id":"the-gate","quantity":1}],"recipient_name":"Reader","recipient_phone":"+855 12345678","delivery_district":"Doun Penh","delivery_commune":"Chakto Mukh","delivery_address":"Street 1"}'

curl -b cookies.txt -X POST http://localhost:8000/api/orders/ORDER_ID/payment \
  -H "Origin: http://localhost:3000"
```

The order remains `pending_payment` after a payment request is created. The
backend does not currently have a callback or provider status-check flow, so a
gateway response is not proof of payment. Ambiguous gateway failures are marked
uncertain and are not automatically retried to avoid duplicate payment requests.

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
