import os
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from app.auth import require_trusted_origin, require_verified_customer
from app.db import get_db
from app.models import (
    Book,
    CustomerAccount,
    Order,
    OrderItem,
    PaymentAttempt,
)
from app.payments import create_khqr_payment

router = APIRouter(prefix="/api/orders", tags=["orders"])
PHONE_PATTERN = re.compile(r"^\+?[0-9\s()-]+$")
DELIVERY_FEE_KHR = Decimal("6000")
FREE_DELIVERY_THRESHOLD_KHR = Decimal("100000")


class OrderItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    book_id: str = Field(min_length=1, max_length=120)
    quantity: int = Field(strict=True, gt=0, le=99)


class OrderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[OrderItemIn] = Field(min_length=1, max_length=50)
    recipient_name: str = Field(min_length=1, max_length=120)
    recipient_phone: str = Field(min_length=8, max_length=32)
    delivery_city: Literal["Phnom Penh"] = "Phnom Penh"
    delivery_district: str = Field(min_length=1, max_length=120)
    delivery_commune: str = Field(min_length=1, max_length=120)
    delivery_address: str = Field(min_length=1, max_length=500)
    delivery_note: str | None = Field(default=None, max_length=1000)


class OrderItemOut(BaseModel):
    book_id: str
    book_title: str
    quantity: int
    unit_price: int
    line_total: int


class OrderOut(BaseModel):
    id: str
    status: str
    payment_request_status: str
    currency: str
    subtotal: int
    delivery_fee: int
    total: int
    recipient_name: str
    recipient_phone: str
    delivery_city: str
    delivery_district: str
    delivery_commune: str
    delivery_address: str
    delivery_note: str | None
    reservation_expires_at: datetime
    created_at: datetime
    items: list[OrderItemOut]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _order_hold_seconds() -> int:
    raw = os.environ.get("ORDER_HOLD_SECONDS", "900").strip()
    try:
        seconds = int(raw)
    except ValueError as error:
        raise HTTPException(
            status_code=503, detail="ORDER_HOLD_SECONDS must be an integer"
        ) from error
    if seconds < 60 or seconds > 86400:
        raise HTTPException(
            status_code=503,
            detail="ORDER_HOLD_SECONDS must be between 60 and 86400",
        )
    return seconds


def _expire_pending_orders(db: Session, now: datetime) -> None:
    db.execute(
        update(Order)
        .where(
            Order.status == "pending_payment",
            Order.reservation_expires_at <= now,
        )
        .values(status="expired", updated_at=now)
    )


def _reserved_quantities(
    db: Session,
    book_ids: list[str],
    now: datetime,
) -> dict[str, int]:
    if not book_ids:
        return {}
    rows = db.execute(
        select(OrderItem.book_id, func.sum(OrderItem.quantity))
        .join(Order, Order.id == OrderItem.order_id)
        .where(
            OrderItem.book_id.in_(book_ids),
            Order.status == "pending_payment",
            Order.reservation_expires_at > now,
        )
        .group_by(OrderItem.book_id)
    ).all()
    return {book_id: int(quantity) for book_id, quantity in rows}


def _available_quantities(
    db: Session,
    books: list[Book],
    now: datetime,
) -> dict[str, int]:
    reserved = _reserved_quantities(db, [book.id for book in books], now)
    return {
        book.id: max(book.stock_quantity - reserved.get(book.id, 0), 0)
        for book in books
    }


def available_stock_by_book_ids(
    db: Session,
    book_ids: list[str],
) -> dict[str, int]:
    books = db.scalars(select(Book).where(Book.id.in_(book_ids))).all()
    return _available_quantities(db, books, _now())


def _clean_required(value: str, field: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise HTTPException(status_code=422, detail=f"{field} is required")
    return normalized


def _clean_phone(value: str) -> str:
    normalized = value.strip()
    digits = "".join(character for character in normalized if character.isdigit())
    if not PHONE_PATTERN.fullmatch(normalized) or not 8 <= len(digits) <= 15:
        raise HTTPException(status_code=422, detail="Enter a valid delivery phone number")
    return normalized


def _as_integer_amount(value: Decimal | float) -> int:
    return int(Decimal(value).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _order_out(order: Order) -> OrderOut:
    payment_status = (
        order.payment_attempt.status if order.payment_attempt else "not_created"
    )
    return OrderOut(
        id=order.id,
        status=order.status,
        payment_request_status=payment_status,
        currency=order.currency,
        subtotal=_as_integer_amount(order.subtotal),
        delivery_fee=_as_integer_amount(order.delivery_fee),
        total=_as_integer_amount(order.total),
        recipient_name=order.recipient_name,
        recipient_phone=order.recipient_phone,
        delivery_city=order.delivery_city,
        delivery_district=order.delivery_district,
        delivery_commune=order.delivery_commune,
        delivery_address=order.delivery_address,
        delivery_note=order.delivery_note,
        reservation_expires_at=order.reservation_expires_at,
        created_at=order.created_at,
        items=[
            OrderItemOut(
                book_id=item.book_id,
                book_title=item.book_title,
                quantity=item.quantity,
                unit_price=_as_integer_amount(item.unit_price),
                line_total=_as_integer_amount(item.line_total),
            )
            for item in order.items
        ],
    )


def _payment_out(order: Order, attempt: PaymentAttempt) -> dict:
    return {
        "order_id": order.id,
        "reference": attempt.reference,
        "amount": _as_integer_amount(order.total),
        "currency": order.currency,
        "method": "khqr",
        "payment_request_status": attempt.status,
        "gateway": attempt.gateway_response,
    }


def _owned_order(
    db: Session,
    order_id: str,
    customer_id: int,
    *,
    lock: bool = False,
) -> Order | None:
    query = (
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.payment_attempt))
        .where(Order.id == order_id, Order.customer_id == customer_id)
    )
    if lock:
        query = query.with_for_update()
    return db.scalar(query)


@router.post(
    "",
    response_model=OrderOut,
    status_code=status.HTTP_201_CREATED,
)
def create_order(
    payload: OrderCreate,
    db: Session = Depends(get_db),
    customer: CustomerAccount = Depends(require_verified_customer),
    _origin: None = Depends(require_trusted_origin),
):
    now = _now()
    _expire_pending_orders(db, now)
    requested: dict[str, int] = {}
    for item in payload.items:
        requested[item.book_id] = requested.get(item.book_id, 0) + item.quantity
        if requested[item.book_id] > 99:
            raise HTTPException(
                status_code=422,
                detail="Combined quantity for a book cannot exceed 99",
            )

    books = db.scalars(
        select(Book)
        .where(Book.id.in_(requested))
        .order_by(Book.id)
        .with_for_update()
    ).all()
    by_id = {book.id: book for book in books}
    if len(by_id) != len(requested):
        raise HTTPException(status_code=409, detail="One or more books are unavailable")

    available = _available_quantities(db, books, now)
    for book_id, quantity in requested.items():
        if available[book_id] < quantity:
            raise HTTPException(
                status_code=409,
                detail=f"Insufficient stock for {by_id[book_id].title}",
            )

    subtotal = Decimal("0")
    order_items: list[OrderItem] = []
    for book_id, quantity in requested.items():
        book = by_id[book_id]
        unit_price = Decimal(book.price).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
        line_total = unit_price * quantity
        subtotal += line_total
        order_items.append(
            OrderItem(
                book_id=book.id,
                book_title=book.title,
                quantity=quantity,
                unit_price=unit_price,
                line_total=line_total,
            )
        )

    delivery_fee = (
        Decimal("0")
        if subtotal > FREE_DELIVERY_THRESHOLD_KHR
        else DELIVERY_FEE_KHR
    )
    order = Order(
        id=str(uuid4()),
        customer_id=customer.id,
        status="pending_payment",
        currency="KHR",
        subtotal=subtotal,
        delivery_fee=delivery_fee,
        total=subtotal + delivery_fee,
        recipient_name=_clean_required(payload.recipient_name, "Recipient name"),
        recipient_phone=_clean_phone(payload.recipient_phone),
        delivery_city="Phnom Penh",
        delivery_district=_clean_required(
            payload.delivery_district, "Delivery district"
        ),
        delivery_commune=_clean_required(
            payload.delivery_commune, "Delivery commune"
        ),
        delivery_address=_clean_required(
            payload.delivery_address, "Delivery address"
        ),
        delivery_note=payload.delivery_note.strip() if payload.delivery_note else None,
        reservation_expires_at=now + timedelta(seconds=_order_hold_seconds()),
        created_at=now,
        updated_at=now,
        items=order_items,
    )
    db.add(order)
    db.commit()
    db.refresh(order)
    return _order_out(order)


@router.get("", response_model=list[OrderOut])
def list_orders(
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    customer: CustomerAccount = Depends(require_verified_customer),
):
    now = _now()
    _expire_pending_orders(db, now)
    orders = db.scalars(
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.payment_attempt))
        .where(Order.customer_id == customer.id)
        .order_by(Order.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    db.commit()
    return [_order_out(order) for order in orders]


@router.get("/{order_id}", response_model=OrderOut)
def get_order(
    order_id: str,
    db: Session = Depends(get_db),
    customer: CustomerAccount = Depends(require_verified_customer),
):
    now = _now()
    _expire_pending_orders(db, now)
    order = _owned_order(db, order_id, customer.id)
    if order is None:
        db.rollback()
        raise HTTPException(status_code=404, detail="Order not found")
    db.commit()
    return _order_out(order)


@router.post("/{order_id}/cancel", response_model=OrderOut)
def cancel_order(
    order_id: str,
    db: Session = Depends(get_db),
    customer: CustomerAccount = Depends(require_verified_customer),
    _origin: None = Depends(require_trusted_origin),
):
    now = _now()
    _expire_pending_orders(db, now)
    order = _owned_order(db, order_id, customer.id, lock=True)
    if order is None:
        db.rollback()
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status == "expired":
        order.status = "expired"
        order.updated_at = now
        db.commit()
        return _order_out(order)
    if order.status == "cancelled":
        db.commit()
        return _order_out(order)
    if order.status != "pending_payment":
        raise HTTPException(status_code=409, detail="Order cannot be cancelled")
    if order.payment_attempt is not None:
        raise HTTPException(
            status_code=409,
            detail="A payment request exists; contact the shop to cancel this order",
        )
    order.status = "cancelled"
    order.updated_at = now
    db.commit()
    return _order_out(order)


@router.post("/{order_id}/payment")
def create_order_payment(
    order_id: str,
    db: Session = Depends(get_db),
    customer: CustomerAccount = Depends(require_verified_customer),
    _origin: None = Depends(require_trusted_origin),
):
    now = _now()
    _expire_pending_orders(db, now)
    order = _owned_order(db, order_id, customer.id, lock=True)
    if order is None:
        db.rollback()
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status != "pending_payment":
        db.commit()
        raise HTTPException(status_code=409, detail="Order is not awaiting payment")

    attempt = db.scalar(
        select(PaymentAttempt)
        .where(PaymentAttempt.order_id == order.id)
        .with_for_update()
    )
    if attempt is not None:
        if attempt.status == "issued":
            db.commit()
            return _payment_out(order, attempt)
        raise HTTPException(
            status_code=409,
            detail="Payment request status is uncertain; do not retry before reconciliation",
        )

    attempt = PaymentAttempt(
        order_id=order.id,
        reference=str(uuid4()),
        status="requesting",
        gateway_response=None,
        created_at=now,
        updated_at=now,
    )
    db.add(attempt)
    db.commit()

    try:
        gateway_reference, gateway_response = create_khqr_payment(
            Decimal(order.total),
            order.currency,
            reference=attempt.reference,
        )
        if gateway_reference != attempt.reference:
            raise HTTPException(
                status_code=502,
                detail="Payment gateway returned a mismatched reference",
            )
    except HTTPException as error:
        current_attempt = db.scalar(
            select(PaymentAttempt).where(PaymentAttempt.order_id == order.id)
        )
        if current_attempt is not None:
            if error.status_code == 502:
                current_attempt.status = "unknown"
                current_attempt.updated_at = _now()
            else:
                db.delete(current_attempt)
            db.commit()
        raise

    current_attempt = db.scalar(
        select(PaymentAttempt).where(PaymentAttempt.order_id == order.id)
    )
    if current_attempt is None:
        raise HTTPException(status_code=500, detail="Payment attempt record was lost")
    current_attempt.status = "issued"
    current_attempt.gateway_response = gateway_response
    current_attempt.updated_at = _now()
    db.commit()
    return _payment_out(order, current_attempt)
