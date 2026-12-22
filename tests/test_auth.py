import hashlib
import hmac
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import get_db
from app.main import app
from app.models import AuthSession, Base, CustomerAccount, PasswordResetToken


class CustomerAuthTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(
            os.environ,
            {
                "FRONTEND_BASE_URL": "http://localhost:3000",
                "SMTP_HOST": "smtp.example",
                "SMTP_PORT": "587",
                "SMTP_FROM": "Bookshop <no-reply@example.com>",
                "SMTP_USERNAME": "smtp-user",
                "SMTP_PASSWORD": "smtp-password",
                "SMTP_USE_SSL": "false",
                "SMTP_STARTTLS": "true",
                "AUTH_COOKIE_SECURE": "false",
                "AUTH_COOKIE_SAMESITE": "lax",
                "CORS_ORIGIN": "http://localhost:3000",
                "AUTH_SESSION_TTL_SECONDS": "3600",
                "EMAIL_VERIFICATION_TTL_SECONDS": "86400",
                "PASSWORD_RESET_TTL_SECONDS": "3600",
                "TELEGRAM_BOT_TOKEN": "test-bot-token",
                "TELEGRAM_AUTH_MAX_AGE_SECONDS": "86400",
            },
        )
        self.environment.start()
        self.engine = create_engine(
            "sqlite+pysqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)

        def override_get_db():
            with Session(self.engine) as session:
                yield session

        app.dependency_overrides[get_db] = override_get_db
        self.migrations = patch("app.main.run_migrations")
        self.migrations.start()
        self.email_sender = patch("app.auth._send_verification_email")
        self.mock_send_email = self.email_sender.start()
        self.reset_email_sender = patch("app.auth._send_password_reset_email")
        self.mock_reset_email = self.reset_email_sender.start()
        self.client_context = TestClient(app)
        self.client = self.client_context.__enter__()

    def tearDown(self):
        self.client_context.__exit__(None, None, None)
        app.dependency_overrides.clear()
        self.mock_send_email.stop()
        self.mock_reset_email.stop()
        self.migrations.stop()
        self.engine.dispose()
        self.environment.stop()

    def register_customer(self, email="reader@example.com"):
        response = self.client.post(
            "/api/auth/register",
            json={"email": email, "password": "correct horse battery"},
        )
        self.assertEqual(response.status_code, 202)
        return response

    def test_registration_verification_login_and_logout(self):
        self.register_customer("Reader@Example.com")
        self.mock_send_email.assert_called_once()
        sent_email, token, _settings = self.mock_send_email.call_args.args
        self.assertEqual(sent_email, "reader@example.com")

        account_response = self.client.get("/api/auth/me")
        self.assertEqual(account_response.status_code, 401)
        unverified_login = self.client.post(
            "/api/auth/login",
            json={"email": "reader@example.com", "password": "correct horse battery"},
        )
        self.assertEqual(unverified_login.status_code, 403)

        verified = self.client.post("/api/auth/verify-email", json={"token": token})
        self.assertEqual(verified.status_code, 200)
        repeated_verification = self.client.post(
            "/api/auth/verify-email", json={"token": token}
        )
        self.assertEqual(repeated_verification.status_code, 400)

        login = self.client.post(
            "/api/auth/login",
            json={"email": "reader@example.com", "password": "correct horse battery"},
        )
        self.assertEqual(login.status_code, 200)
        self.assertTrue(login.json()["email_verified"])
        self.assertIn("httponly", login.headers["set-cookie"].lower())

        with Session(self.engine) as session:
            auth_session = session.scalar(select(AuthSession))
            self.assertIsNotNone(auth_session)
            self.assertNotEqual(
                auth_session.token_hash,
                self.client.cookies.get("bookshop_session"),
            )

        current_customer = self.client.get("/api/auth/me")
        self.assertEqual(current_customer.status_code, 200)
        self.assertEqual(current_customer.json()["email"], "reader@example.com")

        logout = self.client.post(
            "/api/auth/logout", headers={"Origin": "http://localhost:3000"}
        )
        self.assertEqual(logout.status_code, 204)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)

    def test_registration_is_case_insensitive_and_does_not_resend_for_duplicates(self):
        self.register_customer("Reader@Example.com")
        duplicate = self.register_customer("reader@example.com")
        self.assertEqual(
            duplicate.json(),
            {"message": "If the account can be registered, a verification email will be sent."},
        )
        self.mock_send_email.assert_called_once()

        with Session(self.engine) as session:
            self.assertEqual(len(session.scalars(select(CustomerAccount)).all()), 1)

    def test_password_policy_and_unverified_checkout_are_enforced(self):
        short_password = self.client.post(
            "/api/auth/register",
            json={"email": "short@example.com", "password": "short"},
        )
        self.assertEqual(short_password.status_code, 422)

        order = self.client.post(
            "/api/orders",
            json={
                "items": [{"book_id": "the-gate", "quantity": 1}],
                "recipient_name": "Reader",
                "recipient_phone": "+855 12345678",
                "delivery_district": "Doun Penh",
                "delivery_commune": "Chakto Mukh",
                "delivery_address": "Street 1",
            },
            headers={"Origin": "http://localhost:3000"},
        )
        self.assertEqual(order.status_code, 401)

        self.register_customer("unverified@example.com")
        login = self.client.post(
            "/api/auth/login",
            json={"email": "unverified@example.com", "password": "correct horse battery"},
        )
        self.assertEqual(login.status_code, 403)

    def test_authenticated_but_unverified_customer_cannot_start_payment(self):
        self.register_customer("unverified@example.com")
        raw_token = "test-session-token"
        with Session(self.engine) as session:
            account = session.scalar(
                select(CustomerAccount).where(
                    CustomerAccount.email == "unverified@example.com"
                )
            )
            now = datetime.now(timezone.utc)
            session.add(
                AuthSession(
                    customer_id=account.id,
                    token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
                    expires_at=now + timedelta(hours=1),
                    created_at=now,
                )
            )
            session.commit()

        self.client.cookies.set("bookshop_session", raw_token)
        response = self.client.post(
            "/api/orders",
            headers={"Origin": "http://localhost:3000"},
            json={
                "items": [{"book_id": "the-gate", "quantity": 1}],
                "recipient_name": "Reader",
                "recipient_phone": "+855 12345678",
                "delivery_district": "Doun Penh",
                "delivery_commune": "Chakto Mukh",
                "delivery_address": "Street 1",
            },
        )
        self.assertEqual(response.status_code, 403)

    def test_failed_email_delivery_allows_immediate_resend(self):
        self.mock_send_email.side_effect = HTTPException(
            status_code=502, detail="Unable to send verification email"
        )
        response = self.client.post(
            "/api/auth/register",
            json={"email": "retry@example.com", "password": "correct horse battery"},
        )
        self.assertEqual(response.status_code, 502)
        self.mock_send_email.side_effect = None

        resend = self.client.post(
            "/api/auth/verification-email",
            json={"email": "retry@example.com"},
        )
        self.assertEqual(resend.status_code, 202)
        self.assertEqual(self.mock_send_email.call_count, 2)

    def test_logout_rejects_untrusted_origins(self):
        response = self.client.post(
            "/api/auth/logout", headers={"Origin": "https://attacker.example"}
        )
        self.assertEqual(response.status_code, 403)

    def test_forgot_and_reset_password(self):
        self.register_customer("reset@example.com")
        account = None
        with Session(self.engine) as session:
            account = session.scalar(
                select(CustomerAccount).where(CustomerAccount.email == "reset@example.com")
            )
            account.is_email_verified = True
            session.commit()

        with patch("app.auth.secrets.token_urlsafe", return_value="reset-test-token"):
            forgot = self.client.post(
                "/api/auth/forgot-password",
                json={"email": "reset@example.com"},
            )
        self.assertEqual(forgot.status_code, 202)
        with Session(self.engine) as session:
            record = session.scalar(select(PasswordResetToken))
            self.assertIsNotNone(record)

        reset = self.client.post(
            "/api/auth/reset-password",
            json={"token": "reset-test-token", "password": "new correct horse battery"},
        )
        self.assertEqual(reset.status_code, 200)

        login = self.client.post(
            "/api/auth/login",
            json={"email": "reset@example.com", "password": "new correct horse battery"},
        )
        self.assertEqual(login.status_code, 200)

    def _telegram_payload(self):
        fields = {
            "id": 123456789,
            "first_name": "Reader",
            "username": "reader",
            "auth_date": int(datetime.now(timezone.utc).timestamp()),
        }
        data_check_string = "\n".join(
            f"{key}={value}" for key, value in sorted(fields.items())
        )
        secret_key = hashlib.sha256(b"test-bot-token").digest()
        fields["hash"] = hmac.new(
            secret_key,
            data_check_string.encode(),
            hashlib.sha256,
        ).hexdigest()
        return fields

    def test_telegram_link_and_login(self):
        self.register_customer("telegram@example.com")
        with Session(self.engine) as session:
            account = session.scalar(
                select(CustomerAccount).where(CustomerAccount.email == "telegram@example.com")
            )
            account.is_email_verified = True
            session.commit()

        login = self.client.post(
            "/api/auth/login",
            json={"email": "telegram@example.com", "password": "correct horse battery"},
        )
        self.assertEqual(login.status_code, 200)

        payload = self._telegram_payload()
        link = self.client.post(
            "/api/auth/telegram/link",
            json=payload,
            headers={"Origin": "http://localhost:3000"},
        )
        self.assertEqual(link.status_code, 200)

        telegram_login = self.client.post(
            "/api/auth/telegram/login",
            json=payload,
            headers={"Origin": "http://localhost:3000"},
        )
        self.assertEqual(telegram_login.status_code, 200)

    def test_registration_fails_when_email_delivery_is_not_configured(self):
        with patch.dict(os.environ, {"SMTP_HOST": ""}):
            response = self.client.post(
                "/api/auth/register",
                json={"email": "reader@example.com", "password": "correct horse battery"},
            )
        self.assertEqual(response.status_code, 503)
        self.mock_send_email.assert_not_called()
        with Session(self.engine) as session:
            self.assertIsNone(
                session.scalar(
                    select(CustomerAccount).where(
                        CustomerAccount.email == "reader@example.com"
                    )
                )
            )


if __name__ == "__main__":
    unittest.main()
