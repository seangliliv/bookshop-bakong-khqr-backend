import os
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import router as auth_router
from app.db import check_db, get_db, run_migrations
from app.models import Book, CartLine
from app.orders import available_stock_by_book_ids, router as orders_router


class HealthOk(BaseModel):
    ok: Literal[True]
    db: Literal[True]


class HealthUnavailable(BaseModel):
    ok: Literal[False]
    db: Literal[False]


class BookOut(BaseModel):
    id: str
    title: str
    author: str
    category: str
    department: str
    price: float
    was: float | None = None
    rating: float
    reviews: int
    cover: str
    badge: dict[str, str] | None = None
    stars: float
    in_stock: bool
    binding: str
    description: str | None = None
    languages: list[str] = []


SEED_BOOKS = [
    ("a-history-of-cambodia", "A History of Cambodia", "David Chandler", "KHMER HISTORY", "Southeast Asian History", 66000, 76000, 4.9, 128, "/covers/history.png", "-13%", "sale", 5, "paperback", ["khmer", "english"]),
    ("the-gate", "The Gate", "François Bizot", "MEMOIR & HISTORY", "Southeast Asian History", 48000, None, 4.8, 94, "/covers/gate.png", "Classic", "classic", 5, "paperback", ["khmer", "english"]),
    ("building-a-second-brain", "Building a Second Brain", "Tiago Forte", "BUSINESS & SELF", "Business & Leadership", 60000, None, 4.7, 210, "/covers/brain.png", "Productivity", "productivity", 4.5, "paperback", ["english"]),
    ("thinking-fast-and-slow", "Thinking, Fast and Slow", "Daniel Kahneman", "PSYCHOLOGY", "Business & Leadership", 58000, None, 4.8, 340, "/covers/thinking.png", "Bestseller", "best", 5, "paperback", ["english"]),
    ("when-clouds-fell", "When Clouds Fell From", "Robert Carmichael", "KHMER HISTORY", "Southeast Asian History", 54000, None, 4.9, 72, "/covers/clouds.png", None, None, 5, "paperback", ["khmer", "english"]),
    ("sapiens", "Sapiens: A Brief History", "Yuval Noah Harari", "ANTHROPLOGY", "Literature & Fiction", 72000, 88000, 4.9, 512, "/covers/sapiens.png", "-18%", "sale", 5, "paperback", ["english"]),
    ("the-little-prince", "The Little Prince", "Antoine de Saint-Exupéry", "CLASSIC & BILINGUAL", "Literature & Fiction", 34000, None, 4.8, 88, "/covers/prince.png", "Bilingual KH/EN", "bi", 5, "paperback", ["khmer", "bilingual"]),
    ("deep-work", "Deep Work", "Cal Newport", "CAREER & FOCUS", "Business & Leadership", 52000, None, 4.7, 154, "/covers/deep.png", None, None, 4.5, "cloth", ["english"]),
]


def to_book_out(book: Book, in_stock: bool | None = None) -> BookOut:
    badge = {"label": book.badge_label, "tone": book.badge_tone or "classic"} if book.badge_label else None
    return BookOut(
        id=book.id, title=book.title, author=book.author, category=book.category,
        department=book.department, price=float(book.price),
        was=float(book.was) if book.was is not None else None,
        rating=float(book.rating), reviews=book.reviews, cover=book.cover,
        badge=badge, stars=float(book.stars),
        in_stock=book.stock_quantity > 0 if in_stock is None else in_stock,
        binding=book.binding, description=book.description,
        languages=book.languages or [],
    )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if os.environ.get("RUN_MIGRATIONS_ON_STARTUP", "true").strip().lower() == "true":
        run_migrations()
    yield


app = FastAPI(title="Bookshop Bakong KHQR", docs_url="/docs", redoc_url="/redoc", openapi_url="/openapi.json", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in os.environ.get("CORS_ORIGIN", "http://localhost:3000").split(",") if origin.strip()],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)
app.include_router(auth_router)
app.include_router(orders_router)


@app.get("/api/health", response_model=HealthOk, responses={503: {"model": HealthUnavailable}})
def health():
    try:
        check_db()
    except Exception:
        return JSONResponse(status_code=503, content={"ok": False, "db": False})
    return {"ok": True, "db": True}


@app.get("/api/books", response_model=list[BookOut])
def list_books(
    department: str | None = None,
    category: str | None = None,
    db: Session = Depends(get_db),
):
    if db.scalar(select(func.count(Book.id))) == 0:
        for seed in SEED_BOOKS:
            db.add(Book(id=seed[0], title=seed[1], author=seed[2], category=seed[3], department=seed[4], price=seed[5], was=seed[6], rating=seed[7], reviews=seed[8], cover=seed[9], badge_label=seed[10], badge_tone=seed[11], stars=seed[12], binding=seed[13], languages=seed[14], stock_quantity=0))
        db.commit()
    statement = select(Book)
    if department:
        statement = statement.where(Book.department == department)
    if category:
        statement = statement.where(Book.category == category)
    books = db.scalars(statement.order_by(Book.title)).all()
    available = available_stock_by_book_ids(db, [book.id for book in books])
    return [
        to_book_out(book, available.get(book.id, 0) > 0)
        for book in books
    ]


@app.get("/api/books/{book_id}", response_model=BookOut)
def get_book(book_id: str, db: Session = Depends(get_db)):
    book = db.get(Book, book_id)
    if book is None:
        raise HTTPException(status_code=404, detail="Book not found")
    available = available_stock_by_book_ids(db, [book_id])
    return to_book_out(book, available.get(book_id, 0) > 0)


class CartLineOut(BaseModel):
    book_id: str
    quantity: int


class CartUpdate(BaseModel):
    book_id: str
    quantity: int


class CategoryOut(BaseModel):
    name: str
    count: int


@app.get("/api/categories", response_model=list[CategoryOut])
def list_categories(db: Session = Depends(get_db)):
    rows = db.execute(
        select(Book.department, func.count(Book.id))
        .group_by(Book.department)
        .order_by(Book.department)
    ).all()
    return [{"name": department, "count": count} for department, count in rows]


@app.get("/api/cart", response_model=list[CartLineOut])
def get_cart(x_cart_session: str = Header(alias="X-Cart-Session"), db: Session = Depends(get_db)):
    if not x_cart_session:
        return []
    lines = db.scalars(select(CartLine).where(CartLine.session_id == x_cart_session)).all()
    return [CartLineOut(book_id=line.book_id, quantity=line.quantity) for line in lines]


@app.put("/api/cart/{book_id}", response_model=CartLineOut)
def put_cart_line(book_id: str, payload: CartUpdate, x_cart_session: str = Header(alias="X-Cart-Session"), db: Session = Depends(get_db)):
    if not x_cart_session:
        raise HTTPException(status_code=400, detail="X-Cart-Session header is required")
    if payload.quantity < 1:
        raise HTTPException(status_code=400, detail="Quantity must be at least 1")
    if db.get(Book, book_id) is None:
        raise HTTPException(status_code=404, detail="Book not found")
    line = db.scalar(select(CartLine).where(CartLine.session_id == x_cart_session, CartLine.book_id == book_id))
    if line is None:
        line = CartLine(session_id=x_cart_session, book_id=book_id, quantity=payload.quantity)
        db.add(line)
    else:
        line.quantity = payload.quantity
    db.commit()
    return CartLineOut(book_id=book_id, quantity=line.quantity)


@app.delete("/api/cart/{book_id}", status_code=204)
def delete_cart_line(book_id: str, x_cart_session: str = Header(alias="X-Cart-Session"), db: Session = Depends(get_db)):
    line = db.scalar(select(CartLine).where(CartLine.session_id == x_cart_session, CartLine.book_id == book_id))
    if line:
        db.delete(line)
        db.commit()
    return None
