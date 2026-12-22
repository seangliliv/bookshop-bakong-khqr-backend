import os
import base64
import hashlib
import hmac
import json
import time
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Security
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import router as auth_router
from app.db import check_db, get_db, run_migrations
from app.models import Book, CartLine, Category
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
    stock_quantity: int
    binding: str
    description: str | None = None
    languages: list[str] = []


class AdminLoginIn(BaseModel):
    email: str
    password: str


class AdminTokenOut(BaseModel):
    access_token: str
    token_type: Literal["bearer"]


class BookCreate(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    title: str = Field(min_length=1, max_length=240)
    author: str = Field(min_length=1, max_length=240)
    category: str = Field(min_length=1, max_length=120)
    department: str = Field(min_length=1, max_length=120)
    price: float = Field(ge=0)
    was: float | None = Field(default=None, ge=0)
    rating: float = Field(default=5, ge=0)
    reviews: int = Field(default=0, ge=0)
    cover: str = Field(min_length=1, max_length=500)
    badge_label: str | None = Field(default=None, max_length=80)
    badge_tone: str | None = Field(default=None, max_length=80)
    stars: float = Field(default=5, ge=0)
    stock_quantity: int = Field(default=0, ge=0)
    binding: str = Field(default="paperback", max_length=120)
    description: str | None = None
    languages: list[str] = []
    category_id: int | None = None


class BookUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=240)
    author: str | None = Field(default=None, min_length=1, max_length=240)
    category: str | None = Field(default=None, min_length=1, max_length=120)
    department: str | None = Field(default=None, min_length=1, max_length=120)
    price: float | None = Field(default=None, ge=0)
    was: float | None = Field(default=None, ge=0)
    rating: float | None = Field(default=None, ge=0)
    reviews: int | None = Field(default=None, ge=0)
    cover: str | None = Field(default=None, min_length=1, max_length=500)
    badge_label: str | None = Field(default=None, max_length=80)
    badge_tone: str | None = Field(default=None, max_length=80)
    stars: float | None = Field(default=None, ge=0)
    stock_quantity: int | None = Field(default=None, ge=0)
    binding: str | None = Field(default=None, max_length=120)
    description: str | None = None
    languages: list[str] | None = None
    category_id: int | None = None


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
        stock_quantity=book.stock_quantity,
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

admin_bearer = HTTPBearer(auto_error=False)


def _base64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _base64url_decode(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _create_admin_token() -> str:
    secret = os.environ.get("JWT_SECRET", "").strip()
    if not secret:
        raise HTTPException(status_code=503, detail="JWT_SECRET is not configured")
    header = _base64url(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _base64url(
        json.dumps(
            {"sub": "admin", "role": "admin", "exp": int(time.time()) + 86400},
            separators=(",", ":"),
        ).encode()
    )
    signing_input = f"{header}.{payload}"
    signature = hmac.new(secret.encode(), signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{_base64url(signature)}"


def require_admin(
    credentials: HTTPAuthorizationCredentials | None = Security(admin_bearer),
) -> None:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="Admin authentication required")
    secret = os.environ.get("JWT_SECRET", "").strip()
    if not secret:
        raise HTTPException(status_code=503, detail="JWT_SECRET is not configured")
    try:
        header, payload, signature = credentials.credentials.split(".")
        signing_input = f"{header}.{payload}"
        expected = hmac.new(
            secret.encode(),
            signing_input.encode(),
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(expected, _base64url_decode(signature)):
            raise HTTPException(status_code=401, detail="Invalid admin token")
        claims = json.loads(_base64url_decode(payload))
        if claims.get("role") != "admin" or claims.get("exp", 0) < int(time.time()):
            raise HTTPException(status_code=401, detail="Invalid admin token")
    except HTTPException:
        raise
    except (ValueError, TypeError, json.JSONDecodeError):
        raise HTTPException(status_code=401, detail="Invalid admin token")


@app.get("/api/health", response_model=HealthOk, responses={503: {"model": HealthUnavailable}})
def health():
    try:
        check_db()
    except Exception:
        return JSONResponse(status_code=503, content={"ok": False, "db": False})
    return {"ok": True, "db": True}


def ensure_categories(db: Session) -> None:
    departments = db.scalars(select(Book.department).distinct()).all()
    changed = False
    for department in departments:
        if not department:
            continue
        category = db.scalar(select(Category).where(Category.name == department))
        if category is None:
            slug = (
                department.lower()
                .replace("&", "and")
                .replace("/", " ")
            )
            slug = "-".join(slug.split())
            category = Category(name=department, slug=slug)
            db.add(category)
            db.flush()
            changed = True
        books = db.scalars(
            select(Book).where(Book.department == department, Book.category_id.is_(None))
        ).all()
        for book in books:
            book.category_id = category.id
            changed = True
    if changed:
        db.commit()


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
    ensure_categories(db)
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


@app.post("/api/admin/login", response_model=AdminTokenOut, include_in_schema=False)
def admin_login(payload: AdminLoginIn):
    email = os.environ.get("ADMIN_EMAIL", "").strip()
    password = os.environ.get("ADMIN_PASSWORD", "")
    secret = os.environ.get("JWT_SECRET", "").strip()
    if not email or not password or not secret:
        raise HTTPException(status_code=503, detail="Admin authentication is not configured")
    if not hmac.compare_digest(payload.email.strip(), email) or not hmac.compare_digest(
        payload.password,
        password,
    ):
        raise HTTPException(status_code=401, detail="Invalid admin credentials")
    return {"access_token": _create_admin_token(), "token_type": "bearer"}


@app.post("/api/books", response_model=BookOut, status_code=201, include_in_schema=False)
def create_book(
    payload: BookCreate,
    db: Session = Depends(get_db),
    _admin: None = Depends(require_admin),
):
    if db.get(Book, payload.id) is not None:
        raise HTTPException(status_code=409, detail="Book already exists")
    book = Book(**payload.model_dump())
    db.add(book)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail="Invalid book data") from error
    db.refresh(book)
    return to_book_out(book)


@app.put("/api/books/{book_id}", response_model=BookOut, include_in_schema=False)
def update_book(
    book_id: str,
    payload: BookUpdate,
    db: Session = Depends(get_db),
    _admin: None = Depends(require_admin),
):
    book = db.get(Book, book_id)
    if book is None:
        raise HTTPException(status_code=404, detail="Book not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(book, key, value)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail="Invalid book data") from error
    db.refresh(book)
    return to_book_out(book)


@app.delete("/api/books/{book_id}", status_code=204, include_in_schema=False)
def delete_book(
    book_id: str,
    db: Session = Depends(get_db),
    _admin: None = Depends(require_admin),
):
    book = db.get(Book, book_id)
    if book is None:
        raise HTTPException(status_code=404, detail="Book not found")
    db.delete(book)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail="Book cannot be deleted") from error
    return None


class CartLineOut(BaseModel):
    book_id: str
    quantity: int


class CartUpdate(BaseModel):
    quantity: int = Field(gt=0)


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
