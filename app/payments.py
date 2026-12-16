import hashlib
import hmac
import json
import logging
import os
import re
import time
from decimal import Decimal, ROUND_HALF_UP
from typing import Any
from uuid import uuid4

import httpx
from fastapi import HTTPException

logger = logging.getLogger(__name__)
PAYMENT_GATEWAY_BASE_URL = os.environ.get(
    "PAY_GATEWAY_BASE_URL", "https://pay.camksn.com"
).rstrip("/")


def _signature(secret: str, client_id: str, timestamp: str, body: bytes) -> str:
    digest = hashlib.sha256(body).hexdigest()
    message = f"{client_id}.{timestamp}.{digest}".encode()
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def create_khqr_payment(
    amount: Decimal,
    currency: str,
    callback_url: str | None = None,
    reference: str | None = None,
) -> tuple[str, dict[str, Any]]:
    client_id = os.environ.get("PAY_ID_CLIENT", "").strip()
    secret = os.environ.get("PAY_SECRET_KEY", "").strip()
    if not client_id or not secret:
        raise HTTPException(
            status_code=503,
            detail="Payment gateway credentials are not configured",
        )

    normalized_currency = currency.strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", normalized_currency):
        raise HTTPException(status_code=503, detail="STORE_CURRENCY must be a 3-letter currency code")

    reference = reference or str(uuid4())
    rounded_amount = amount.quantize(
        Decimal("1") if normalized_currency == "KHR" else Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )
    serialized_amount = (
        int(rounded_amount)
        if normalized_currency == "KHR"
        else float(rounded_amount)
    )
    body = json.dumps(
        {
            "reference": reference,
            "method": "khqr",
            "amount": serialized_amount,
            "currency": normalized_currency,
            "callback_url": callback_url,
        },
        separators=(",", ":"),
    ).encode()
    timestamp = str(int(time.time()))

    try:
        response = httpx.post(
            f"{PAYMENT_GATEWAY_BASE_URL}/v1/payments",
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-Client-Id": client_id,
                "X-Timestamp": timestamp,
                "X-Signature": _signature(secret, client_id, timestamp, body),
            },
            timeout=15,
        )
        response.raise_for_status()
        gateway_result = response.json()
    except httpx.HTTPError as error:
        logger.warning("Payment gateway request failed: %s", type(error).__name__)
        raise HTTPException(status_code=502, detail="Payment gateway request failed") from error
    except ValueError as error:
        logger.warning("Payment gateway returned invalid JSON")
        raise HTTPException(status_code=502, detail="Payment gateway returned an invalid response") from error

    if not isinstance(gateway_result, dict):
        raise HTTPException(status_code=502, detail="Payment gateway returned an invalid response")
    return reference, gateway_result
