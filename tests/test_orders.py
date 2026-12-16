import hashlib
import os
import secrets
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
from app.models import AuthSession, Base, Book, CustomerAccount, Order, PaymentAttempt


class OrderCheckoutTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(
            os.environ,
            {
                "AUTH_COOKIE_SECURE": "false",
                "AUTH_COOKIE_SAMESITE": "lax",
                "AUTH_SESSION_TTL_SECONDS": "3600",
                "CORS_ORIGIN": "http://localhost:3000",
                "ORDER_HOLD_SECONDS": "900",
            },
        )
        self.environment.start()
        self.engine = create_engine(
            "sqlite+pysqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.customer_id = self._create_customer()
        self._create_book("test-book", 50000, 5)

        def override_get_db():
            with Session(self.engine) as session:
                yield session

        app.dependency_overrides[get_db] = override_get_db
        self.migrations = patch("app.main.run_migrations")
        self.migrations.start()
        self.client_context = TestClient(app)
        self.client = self.client_context.__enter__()
        self.session_token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        with Session(self.engine) as session:
            session.add(
                AuthSession(
                    customer_id=self.customer_id,
                    token_hash=hashlib.sha256(
                        self.session_token.encode()
                    ).hexdigest(),
                    expires_at=now + timedelta(hours=1),
                    created_at=now,
                )
            )
            session.commit()
        self.client.cookies.set("bookshop_session", self.session_token)

    def tearDown(self):
        self.client_context.__exit__(None, None, None)
        app.dependency_overrides.clear()
        self.migrations.stop()
        self.engine.dispose()
        self.environment.stop()

    def _create_customer(self) -> int:
        now = datetime.now(timezone.utc)
        with Session(self.engine) as session:
            customer = CustomerAccount(
                email="checkout@example.com",
                password_hash="not-used-in-this-test",
                is_email_verified=True,
                created_at=now,
            )
            session.add(customer)
            session.flush()
            customer_id = customer.id
            session.commit()
            return customer_id

    def _create_book(self, book_id: str, price: int, stock: int) -> None:
        with Session(self.engine) as session:
            session.add(
                Book(
                    id=book_id,
                    title="Test Book",
                    author="Test Author",
                    category="Test",
                    department="Test",
                    price=price,
                    cover="/covers/test.png",
                    stock_quantity=stock,
                )
            )
            session.commit()

    @staticmethod
    def _order_payload(quantity: int = 1) -> dict:
        return {
            "items": [{"book_id": "test-book", "quantity": quantity}],
            "recipient_name": "Reader",
            "recipient_phone": "+855 12345678",
            "delivery_district": "Doun Penh",
            "delivery_commune": "Chakto Mukh",
            "delivery_address": "Street 1",
        }

    def _create_order(self, quantity: int = 1):
        return self.client.post(
            "/api/orders",
            headers={"Origin": "http://localhost:3000"},
            json=self._order_payload(quantity),
        )

    def test_orders_calculate_khr_delivery_and_ignore_client_totals(self):
        exact_threshold = self._create_order(quantity=2)
        self.assertEqual(exact_threshold.status_code, 201)
        self.assertEqual(exact_threshold.json()["currency"], "KHR")
        self.assertEqual(exact_threshold.json()["subtotal"], 100000)
        self.assertEqual(exact_threshold.json()["delivery_fee"], 6000)
        self.assertEqual(exact_threshold.json()["total"], 106000)
        self.assertEqual(exact_threshold.json()["status"], "pending_payment")

        above_threshold_payload = self._order_payload(quantity=3)
        above_threshold_payload["total"] = 1
        rejected = self.client.post(
            "/api/orders",
            headers={"Origin": "http://localhost:3000"},
            json=above_threshold_payload,
        )
        self.assertEqual(rejected.status_code, 422)

        above_threshold = self._create_order(quantity=3)
        self.assertEqual(above_threshold.status_code, 201)
        self.assertEqual(above_threshold.json()["subtotal"], 150000)
        self.assertEqual(above_threshold.json()["delivery_fee"], 0)
        self.assertEqual(above_threshold.json()["total"], 150000)

    def test_only_phnom_penh_and_available_stock_can_be_ordered(self):
        outside_area = self._order_payload()
        outside_area["delivery_city"] = "Siem Reap"
        rejected_area = self.client.post(
            "/api/orders",
            headers={"Origin": "http://localhost:3000"},
            json=outside_area,
        )
        self.assertEqual(rejected_area.status_code, 422)

        with Session(self.engine) as session:
            book = session.get(Book, "test-book")
            book.stock_quantity = 0
            session.commit()

        out_of_stock = self._create_order()
        self.assertEqual(out_of_stock.status_code, 409)

    def test_pending_orders_reserve_stock_and_cancellation_releases_it(self):
        first = self._create_order(quantity=2)
        self.assertEqual(first.status_code, 201)
        self.assertTrue(self.client.get("/api/books/test-book").json()["in_stock"])

        too_many = self._create_order(quantity=4)
        self.assertEqual(too_many.status_code, 409)

        cancelled = self.client.post(
            f"/api/orders/{first.json()['id']}/cancel",
            headers={"Origin": "http://localhost:3000"},
        )
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(cancelled.json()["status"], "cancelled")

        after_cancel = self._create_order(quantity=5)
        self.assertEqual(after_cancel.status_code, 201)
        self.assertFalse(self.client.get("/api/books/test-book").json()["in_stock"])

    def test_expired_reservations_release_stock_and_expire_orders(self):
        base_time = datetime.now(timezone.utc)
        with patch("app.orders._now", return_value=base_time):
            first = self._create_order(quantity=5)
        self.assertEqual(first.status_code, 201)

        with patch("app.orders._now", return_value=base_time + timedelta(seconds=901)):
            second = self._create_order(quantity=5)
            old_order = self.client.get(f"/api/orders/{first.json()['id']}")

        self.assertEqual(second.status_code, 201)
        self.assertEqual(old_order.status_code, 200)
        self.assertEqual(old_order.json()["status"], "expired")

    def test_payment_request_is_order_linked_cached_and_never_marks_paid(self):
        order = self._create_order(quantity=1)
        self.assertEqual(order.status_code, 201)
        gateway_response = {"qr": "sample-qr"}

        def issue_payment(_amount, currency, reference):
            self.assertEqual(currency, "KHR")
            return reference, gateway_response

        with patch(
            "app.orders.create_khqr_payment",
            side_effect=issue_payment,
        ) as create_payment:
            first = self.client.post(
                f"/api/orders/{order.json()['id']}/payment",
                headers={"Origin": "http://localhost:3000"},
            )
            second = self.client.post(
                f"/api/orders/{order.json()['id']}/payment",
                headers={"Origin": "http://localhost:3000"},
            )

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.json()["payment_request_status"], "issued")
        self.assertEqual(first.json()["gateway"], gateway_response)
        create_payment.assert_called_once()

        details = self.client.get(f"/api/orders/{order.json()['id']}")
        self.assertEqual(details.json()["status"], "pending_payment")
        self.assertEqual(details.json()["payment_request_status"], "issued")

    def test_ambiguous_gateway_failure_is_not_retried(self):
        order = self._create_order(quantity=1)
        with patch(
            "app.orders.create_khqr_payment",
            side_effect=HTTPException(status_code=502, detail="Gateway unavailable"),
        ) as create_payment:
            first = self.client.post(
                f"/api/orders/{order.json()['id']}/payment",
                headers={"Origin": "http://localhost:3000"},
            )
            retry = self.client.post(
                f"/api/orders/{order.json()['id']}/payment",
                headers={"Origin": "http://localhost:3000"},
            )

        self.assertEqual(first.status_code, 502)
        self.assertEqual(retry.status_code, 409)
        create_payment.assert_called_once()
        with Session(self.engine) as session:
            attempt = session.scalar(select(PaymentAttempt))
            self.assertEqual(attempt.status, "unknown")


if __name__ == "__main__":
    unittest.main()
