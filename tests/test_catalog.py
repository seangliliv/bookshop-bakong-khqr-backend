import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import get_db
from app.main import app
from app.models import Base, Book, Category


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(
            os.environ,
            {
                "CORS_ORIGIN": "http://localhost:3000",
                "FRONTEND_BASE_URL": "https://bookshop.example",
                "JWT_SECRET": "test-admin-secret",
                "ADMIN_EMAIL": "admin@example.com",
                "ADMIN_PASSWORD": "admin-password",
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
        self.client_context = TestClient(app)
        self.client = self.client_context.__enter__()

        with Session(self.engine) as session:
            session.add_all(
                [
                    Book(
                        id="history-one",
                        title="History One",
                        author="Author",
                        category="KHMER HISTORY",
                        department="Southeast Asian History",
                        price=48000,
                        rating=5,
                        reviews=1,
                        cover="/history.png",
                        stars=5,
                        stock_quantity=2,
                        binding="paperback",
                        languages=["english"],
                    ),
                    Book(
                        id="history-two",
                        title="History Two",
                        author="Author",
                        category="KHMER HISTORY",
                        department="Southeast Asian History",
                        price=52000,
                        rating=5,
                        reviews=1,
                        cover="/history-two.png",
                        stars=5,
                        stock_quantity=1,
                        binding="paperback",
                        languages=["english"],
                    ),
                    Book(
                        id="business-one",
                        title="Business One",
                        author="Author",
                        category="BUSINESS & SELF",
                        department="Business & Leadership",
                        price=60000,
                        rating=5,
                        reviews=1,
                        cover="/business.png",
                        stars=5,
                        stock_quantity=1,
                        binding="paperback",
                        languages=["english"],
                    ),
                ]
            )
            session.commit()

    def tearDown(self):
        self.client_context.__exit__(None, None, None)
        app.dependency_overrides.clear()
        self.migrations.stop()
        self.engine.dispose()
        self.environment.stop()

    def test_categories_return_department_counts(self):
        response = self.client.get("/api/categories")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            [
                {"name": "Business & Leadership", "count": 1},
                {"name": "Southeast Asian History", "count": 2},
            ],
        )

    def test_books_populate_category_table_links(self):
        response = self.client.get("/api/books")
        self.assertEqual(response.status_code, 200)
        with Session(self.engine) as session:
            categories = session.scalars(select(Category).order_by(Category.name)).all()
            self.assertEqual(
                [category.name for category in categories],
                ["Business & Leadership", "Southeast Asian History"],
            )
            linked = session.scalars(
                select(Book).where(Book.category_id.is_not(None))
            ).all()
            self.assertEqual(len(linked), 3)

    def test_books_filter_by_department_and_category(self):
        department = self.client.get(
            "/api/books",
            params={"department": "Southeast Asian History"},
        )
        self.assertEqual(department.status_code, 200)
        self.assertEqual(
            [book["id"] for book in department.json()],
            ["history-one", "history-two"],
        )

        category = self.client.get(
            "/api/books",
            params={"category": "BUSINESS & SELF"},
        )
        self.assertEqual(category.status_code, 200)
        self.assertEqual([book["id"] for book in category.json()], ["business-one"])

    def test_admin_can_create_update_and_delete_book(self):
        login = self.client.post(
            "/api/admin/login",
            json={"email": "admin@example.com", "password": "admin-password"},
        )
        self.assertEqual(login.status_code, 200)
        token = login.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        created = self.client.post(
            "/api/books",
            headers=headers,
            json={
                "id": "admin-created",
                "title": "Admin Created",
                "author": "Author",
                "category": "TEST",
                "department": "Test Department",
                "price": 10000,
                "cover": "/admin-created.png",
            },
        )
        self.assertEqual(created.status_code, 201)

        updated = self.client.put(
            "/api/books/admin-created",
            headers=headers,
            json={"title": "Updated Title", "stock_quantity": 3},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["title"], "Updated Title")

        deleted = self.client.delete(
            "/api/books/admin-created",
            headers=headers,
        )
        self.assertEqual(deleted.status_code, 204)

    def test_cart_update_accepts_quantity_only_body(self):
        response = self.client.put(
            "/api/cart/history-one",
            headers={"X-Cart-Session": "catalog-test"},
            json={"quantity": 2},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"book_id": "history-one", "quantity": 2})


if __name__ == "__main__":
    unittest.main()
