from sqlalchemy import JSON, Boolean, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Category(Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True)
    books: Mapped[list["Book"]] = relationship(back_populates="category_rel")


class Book(Base):
    __tablename__ = "books"

    id: Mapped[str] = mapped_column(String(120), primary_key=True)
    title: Mapped[str] = mapped_column(String(240))
    author: Mapped[str] = mapped_column(String(240))
    category: Mapped[str] = mapped_column(String(120))
    department: Mapped[str] = mapped_column(String(120))
    price: Mapped[float] = mapped_column(Numeric(10, 2))
    was: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)
    rating: Mapped[float] = mapped_column(Numeric(3, 2), default=5)
    reviews: Mapped[int] = mapped_column(Integer, default=0)
    cover: Mapped[str] = mapped_column(String(500))
    badge_label: Mapped[str | None] = mapped_column(String(80), nullable=True)
    badge_tone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    stars: Mapped[float] = mapped_column(Numeric(3, 1), default=5)
    in_stock: Mapped[bool] = mapped_column(Boolean, default=True)
    binding: Mapped[str] = mapped_column(String(40), default="paperback")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    languages: Mapped[list[str]] = mapped_column(JSON, default=list)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"), nullable=True)

    category_rel: Mapped[Category | None] = relationship(back_populates="books", foreign_keys=[category_id])


class CartLine(Base):
    __tablename__ = "cart_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[str] = mapped_column(String(120), index=True)
    book_id: Mapped[str] = mapped_column(ForeignKey("books.id"))
    quantity: Mapped[int] = mapped_column(Integer, default=1)
