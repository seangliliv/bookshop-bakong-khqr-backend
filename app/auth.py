import hashlib
import hmac
import logging
import os
import re
import secrets
import smtplib
import ssl
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import parseaddr
from typing import Literal
from urllib.parse import urlparse

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import (
    AuthSession,
    CustomerAccount,
    EmailVerificationToken,
    PasswordResetToken,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/auth", tags=["customer auth"])
password_hasher = PasswordHasher()
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
GENERIC_VERIFICATION_MESSAGE = (
    "If the account can be registered, a verification email will be sent."
)
GENERIC_RESEND_MESSAGE = "If the account is eligible, a verification email will be sent."
GENERIC_PASSWORD_RESET_MESSAGE = (
    "If the account is eligible, a password reset email will be sent."
)


class CredentialsIn(BaseModel):
    email: str
    password: str


class EmailIn(BaseModel):
    email: str


class VerificationIn(BaseModel):
    token: str


class ForgotPasswordIn(BaseModel):
    email: str


class ResetPasswordIn(BaseModel):
    token: str
    password: str


class TelegramAuthIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    first_name: str
    last_name: str | None = None
    username: str | None = None
    photo_url: str | None = None
    auth_date: int
    hash: str


class MessageOut(BaseModel):
    message: str


class CustomerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    email_verified: bool
    created_at: datetime


@dataclass(frozen=True)
class MailSettings:
    host: str
    port: int
    sender: str
    frontend_url: str
    username: str | None
    password: str | None
    use_ssl: bool
    starttls: bool


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _positive_int(name: str, default: int, maximum: int) -> int:
    raw = os.environ.get(name, str(default))
    try:
        value = int(raw)
    except ValueError as error:
        raise HTTPException(status_code=503, detail=f"{name} must be an integer") from error
    if value < 1 or value > maximum:
        raise HTTPException(status_code=503, detail=f"{name} is outside the allowed range")
    return value


def _cookie_settings() -> tuple[str, bool, Literal["lax", "strict", "none"], int]:
    name = os.environ.get("AUTH_COOKIE_NAME", "bookshop_session").strip()
    secure_value = os.environ.get("AUTH_COOKIE_SECURE", "true").strip().lower()
    same_site = os.environ.get("AUTH_COOKIE_SAMESITE", "lax").strip().lower()
    if not name or secure_value not in {"true", "false"}:
        raise HTTPException(status_code=503, detail="Invalid authentication cookie configuration")
    if same_site not in {"lax", "strict", "none"}:
        raise HTTPException(status_code=503, detail="AUTH_COOKIE_SAMESITE must be lax, strict, or none")
    secure = secure_value == "true"
    if same_site == "none" and not secure:
        raise HTTPException(status_code=503, detail="SameSite=None requires secure cookies")
    ttl = _positive_int("AUTH_SESSION_TTL_SECONDS", 604800, 7776000)
    return name, secure, same_site, ttl


def _mail_settings() -> MailSettings:
    host = os.environ.get("SMTP_HOST", "").strip()
    sender = os.environ.get("SMTP_FROM", "").strip()
    frontend_url = os.environ.get("FRONTEND_BASE_URL", "").strip().rstrip("/")
    if not host or not sender or not frontend_url:
        raise HTTPException(
            status_code=503,
            detail="Email verification is not configured",
        )
    parsed_url = urlparse(frontend_url)
    if (
        parsed_url.scheme not in {"http", "https"}
        or not parsed_url.netloc
        or parsed_url.query
        or parsed_url.fragment
    ):
        raise HTTPException(status_code=503, detail="FRONTEND_BASE_URL must be an HTTP(S) URL")
    _, sender_address = parseaddr(sender)
    if (
        "\r" in sender
        or "\n" in sender
        or not EMAIL_PATTERN.fullmatch(sender_address)
    ):
        raise HTTPException(status_code=503, detail="SMTP_FROM must contain a valid email address")

    username = os.environ.get("SMTP_USERNAME", "").strip() or None
    password = os.environ.get("SMTP_PASSWORD", "") or None
    if bool(username) != bool(password):
        raise HTTPException(
            status_code=503,
            detail="SMTP_USERNAME and SMTP_PASSWORD must be configured together",
        )
    use_ssl = os.environ.get("SMTP_USE_SSL", "false").strip().lower() == "true"
    starttls = os.environ.get("SMTP_STARTTLS", "true").strip().lower() == "true"
    if use_ssl and starttls:
        raise HTTPException(
            status_code=503,
            detail="Configure either SMTP_USE_SSL or SMTP_STARTTLS, not both",
        )
    if not use_ssl and not starttls:
        raise HTTPException(status_code=503, detail="SMTP TLS must be enabled")
    try:
        port = int(os.environ.get("SMTP_PORT", "587"))
    except ValueError as error:
        raise HTTPException(status_code=503, detail="SMTP_PORT must be an integer") from error
    if port < 1 or port > 65535:
        raise HTTPException(status_code=503, detail="SMTP_PORT is outside the allowed range")

    return MailSettings(
        host=host,
        port=port,
        sender=sender,
        frontend_url=frontend_url,
        username=username,
        password=password,
        use_ssl=use_ssl,
        starttls=starttls,
    )


def _normalize_email(email: str) -> str:
    normalized = email.strip().lower()
    if len(normalized) > 320 or not EMAIL_PATTERN.fullmatch(normalized):
        raise HTTPException(status_code=422, detail="Enter a valid email address")
    return normalized


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def require_trusted_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    allowed_origins = {
        value.strip()
        for value in os.environ.get(
            "CORS_ORIGIN", "http://localhost:3000"
        ).split(",")
        if value.strip()
    }
    if origin not in allowed_origins:
        raise HTTPException(status_code=403, detail="Request origin is not allowed")


def _verification_token(db: Session, account: CustomerAccount) -> tuple[str, EmailVerificationToken]:
    token = secrets.token_urlsafe(32)
    ttl = _positive_int("EMAIL_VERIFICATION_TTL_SECONDS", 86400, 604800)
    record = EmailVerificationToken(
        customer_id=account.id,
        token_hash=_hash_token(token),
        expires_at=_now() + timedelta(seconds=ttl),
        created_at=_now(),
    )
    db.add(record)
    return token, record


def _send_verification_email(email: str, token: str, settings: MailSettings) -> None:
    verification_url = f"{settings.frontend_url}/verify-email?token={token}"
    message = EmailMessage()
    message["Subject"] = "Verify your Bookshop account"
    message["From"] = settings.sender
    message["To"] = email
    message.set_content(
        "Verify your Bookshop account by opening this link:\n\n"
        f"{verification_url}\n\n"
        "This link expires soon. If you did not create an account, ignore this email."
    )

    try:
        context = ssl.create_default_context()
        if settings.use_ssl:
            smtp_connection = smtplib.SMTP_SSL(
                settings.host, settings.port, timeout=10, context=context
            )
        else:
            smtp_connection = smtplib.SMTP(settings.host, settings.port, timeout=10)
        with smtp_connection as smtp:
            if settings.starttls:
                smtp.starttls(context=context)
            if settings.username and settings.password:
                smtp.login(settings.username, settings.password)
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException) as error:
        logger.warning("Verification email delivery failed: %s", type(error).__name__)
        raise HTTPException(
            status_code=502,
            detail="Unable to send verification email",
        ) from error


def _send_password_reset_email(email: str, token: str, settings: MailSettings) -> None:
    reset_url = f"{settings.frontend_url}/reset-password?token={token}"
    message = EmailMessage()
    message["Subject"] = "Reset your Bookshop password"
    message["From"] = settings.sender
    message["To"] = email
    message.set_content(
        "Reset your Bookshop password by opening this link:\n\n"
        f"{reset_url}\n\n"
        "This link expires soon. If you did not request a password reset, ignore this email."
    )
    try:
        context = ssl.create_default_context()
        smtp_connection = (
            smtplib.SMTP_SSL(settings.host, settings.port, timeout=10, context=context)
            if settings.use_ssl
            else smtplib.SMTP(settings.host, settings.port, timeout=10)
        )
        with smtp_connection as smtp:
            if settings.starttls:
                smtp.starttls(context=context)
            if settings.username and settings.password:
                smtp.login(settings.username, settings.password)
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException) as error:
        logger.warning("Password reset email delivery failed: %s", type(error).__name__)
        raise HTTPException(
            status_code=502,
            detail="Unable to send password reset email",
        ) from error


def _deliver_verification_email(
    db: Session,
    account: CustomerAccount,
    email: str,
    token: str,
    record: EmailVerificationToken,
    settings: MailSettings,
) -> None:
    try:
        _send_verification_email(email, token, settings)
    except HTTPException:
        db.delete(record)
        db.commit()
        raise


def _to_customer_out(account: CustomerAccount) -> CustomerOut:
    return CustomerOut(
        id=account.id,
        email=account.email,
        email_verified=account.is_email_verified,
        created_at=account.created_at,
    )


@router.post(
    "/register",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=MessageOut,
)
def register(payload: CredentialsIn, db: Session = Depends(get_db)):
    settings = _mail_settings()
    email = _normalize_email(payload.email)
    if len(payload.password) < 12 or len(payload.password) > 128:
        raise HTTPException(
            status_code=422,
            detail="Password must be between 12 and 128 characters",
        )
    if db.scalar(select(CustomerAccount.id).where(CustomerAccount.email == email)) is not None:
        return {"message": GENERIC_VERIFICATION_MESSAGE}

    account = CustomerAccount(
        email=email,
        password_hash=password_hasher.hash(payload.password),
        is_email_verified=False,
        created_at=_now(),
    )
    db.add(account)
    try:
        db.flush()
        token, record = _verification_token(db, account)
        db.commit()
    except IntegrityError as error:
        db.rollback()
        message = str(error.orig).lower()
        if (
            "customer_accounts.email" in message
            or "customer_accounts_email_key" in message
        ):
            return {"message": GENERIC_VERIFICATION_MESSAGE}
        raise

    _deliver_verification_email(db, account, email, token, record, settings)
    return {"message": GENERIC_VERIFICATION_MESSAGE}


@router.post(
    "/verification-email",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=MessageOut,
)
def resend_verification(payload: EmailIn, db: Session = Depends(get_db)):
    settings = _mail_settings()
    email = _normalize_email(payload.email)
    account = db.scalar(select(CustomerAccount).where(CustomerAccount.email == email))
    if account is None or account.is_email_verified:
        return {"message": GENERIC_RESEND_MESSAGE}

    recent_token = db.scalar(
        select(EmailVerificationToken)
        .where(
            EmailVerificationToken.customer_id == account.id,
            EmailVerificationToken.created_at > _now() - timedelta(seconds=60),
        )
        .limit(1)
    )
    if recent_token is not None:
        return {"message": GENERIC_RESEND_MESSAGE}

    db.execute(
        delete(EmailVerificationToken).where(
            EmailVerificationToken.customer_id == account.id
        )
    )
    token, record = _verification_token(db, account)
    db.commit()
    _deliver_verification_email(db, account, email, token, record, settings)
    return {"message": GENERIC_RESEND_MESSAGE}


@router.post(
    "/forgot-password",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=MessageOut,
)
def forgot_password(payload: ForgotPasswordIn, db: Session = Depends(get_db)):
    settings = _mail_settings()
    email = _normalize_email(payload.email)
    account = db.scalar(select(CustomerAccount).where(CustomerAccount.email == email))
    if account is None:
        return {"message": GENERIC_PASSWORD_RESET_MESSAGE}

    recent_token = db.scalar(
        select(PasswordResetToken)
        .where(
            PasswordResetToken.customer_id == account.id,
            PasswordResetToken.created_at > _now() - timedelta(seconds=60),
        )
        .limit(1)
    )
    if recent_token is not None:
        return {"message": GENERIC_PASSWORD_RESET_MESSAGE}

    db.execute(delete(PasswordResetToken).where(PasswordResetToken.customer_id == account.id))
    token = secrets.token_urlsafe(32)
    ttl = _positive_int("PASSWORD_RESET_TTL_SECONDS", 3600, 604800)
    record = PasswordResetToken(
        customer_id=account.id,
        token_hash=_hash_token(token),
        expires_at=_now() + timedelta(seconds=ttl),
        created_at=_now(),
    )
    db.add(record)
    db.commit()
    try:
        _send_password_reset_email(email, token, settings)
    except HTTPException:
        db.delete(record)
        db.commit()
        raise
    return {"message": GENERIC_PASSWORD_RESET_MESSAGE}


@router.post("/reset-password", response_model=MessageOut)
def reset_password(payload: ResetPasswordIn, db: Session = Depends(get_db)):
    if len(payload.password) < 12 or len(payload.password) > 128:
        raise HTTPException(
            status_code=422,
            detail="Password must be between 12 and 128 characters",
        )
    record = db.scalar(
        select(PasswordResetToken).where(
            PasswordResetToken.token_hash == _hash_token(payload.token),
            PasswordResetToken.expires_at > _now(),
        ).with_for_update()
    )
    if record is None:
        raise HTTPException(status_code=400, detail="Password reset link is invalid or expired")
    account = db.get(CustomerAccount, record.customer_id)
    if account is None:
        db.delete(record)
        db.commit()
        raise HTTPException(status_code=400, detail="Password reset link is invalid or expired")
    account.password_hash = password_hasher.hash(payload.password)
    db.execute(delete(AuthSession).where(AuthSession.customer_id == account.id))
    db.execute(delete(PasswordResetToken).where(PasswordResetToken.customer_id == account.id))
    db.commit()
    return {"message": "Password reset successfully."}


@router.post("/verify-email", response_model=MessageOut)
def verify_email(payload: VerificationIn, db: Session = Depends(get_db)):
    if len(payload.token) < 32 or len(payload.token) > 128:
        raise HTTPException(status_code=400, detail="Verification link is invalid or expired")
    now = _now()
    record = db.scalar(
        select(EmailVerificationToken).where(
            EmailVerificationToken.token_hash == _hash_token(payload.token),
            EmailVerificationToken.expires_at > now,
        ).with_for_update()
    )
    if record is None:
        raise HTTPException(status_code=400, detail="Verification link is invalid or expired")

    account = db.get(CustomerAccount, record.customer_id)
    if account is None:
        db.delete(record)
        db.commit()
        raise HTTPException(status_code=400, detail="Verification link is invalid or expired")
    account.is_email_verified = True
    db.execute(
        delete(EmailVerificationToken).where(
            EmailVerificationToken.customer_id == account.id
        )
    )
    db.commit()
    return {"message": "Email verified. You can now sign in."}


@router.post("/login", response_model=CustomerOut)
def login(
    payload: CredentialsIn,
    response: Response,
    db: Session = Depends(get_db),
):
    email = _normalize_email(payload.email)
    if len(payload.password) > 128:
        raise HTTPException(status_code=422, detail="Password is too long")
    account = db.scalar(select(CustomerAccount).where(CustomerAccount.email == email))

    if account is None:
        password_hasher.hash(payload.password)
        raise HTTPException(status_code=401, detail="Invalid email or password")
    try:
        password_hasher.verify(account.password_hash, payload.password)
    except VerificationError as error:
        raise HTTPException(status_code=401, detail="Invalid email or password") from error
    if not account.is_email_verified:
        raise HTTPException(status_code=403, detail="Verify your email before signing in")

    _create_customer_session(account, response, db)
    return _to_customer_out(account)


def _create_customer_session(
    account: CustomerAccount,
    response: Response,
    db: Session,
) -> None:
    cookie_name, secure, same_site, ttl = _cookie_settings()
    now = _now()
    db.execute(
        delete(AuthSession).where(
            AuthSession.customer_id == account.id,
            AuthSession.expires_at <= now,
        )
    )
    raw_token = secrets.token_urlsafe(32)
    db.add(
        AuthSession(
            customer_id=account.id,
            token_hash=_hash_token(raw_token),
            expires_at=now + timedelta(seconds=ttl),
            created_at=now,
        )
    )
    db.commit()
    response.set_cookie(
        key=cookie_name,
        value=raw_token,
        max_age=ttl,
        httponly=True,
        secure=secure,
        samesite=same_site,
        path="/",
    )


def get_current_customer(
    request: Request,
    db: Session = Depends(get_db),
) -> CustomerAccount:
    cookie_name, _, _, _ = _cookie_settings()
    raw_token = request.cookies.get(cookie_name)
    if not raw_token:
        raise HTTPException(status_code=401, detail="Authentication required")

    session = db.scalar(
        select(AuthSession).where(
            AuthSession.token_hash == _hash_token(raw_token),
            AuthSession.expires_at > _now(),
        )
    )
    account = db.get(CustomerAccount, session.customer_id) if session else None
    if account is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return account


def _verify_telegram_auth(payload: TelegramAuthIn) -> None:
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not bot_token:
        raise HTTPException(status_code=503, detail="Telegram login is not configured")

    fields = {
        "id": payload.id,
        "first_name": payload.first_name,
        "last_name": payload.last_name,
        "username": payload.username,
        "photo_url": payload.photo_url,
        "auth_date": payload.auth_date,
    }
    data_check_string = "\n".join(
        f"{key}={value}"
        for key, value in sorted(fields.items())
        if value is not None
    )
    secret_key = hashlib.sha256(bot_token.encode()).digest()
    expected_hash = hmac.new(
        secret_key,
        data_check_string.encode(),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected_hash, payload.hash):
        raise HTTPException(status_code=401, detail="Invalid Telegram authentication")

    max_age = _positive_int("TELEGRAM_AUTH_MAX_AGE_SECONDS", 86400, 604800)
    if abs(int(_now().timestamp()) - payload.auth_date) > max_age:
        raise HTTPException(status_code=401, detail="Telegram authentication has expired")


@router.post("/telegram/link", response_model=CustomerOut)
def link_telegram(
    payload: TelegramAuthIn,
    account: CustomerAccount = Depends(get_current_customer),
    db: Session = Depends(get_db),
    _origin: None = Depends(require_trusted_origin),
):
    _verify_telegram_auth(payload)
    existing = db.scalar(
        select(CustomerAccount).where(CustomerAccount.telegram_id == payload.id)
    )
    if existing is not None and existing.id != account.id:
        raise HTTPException(status_code=409, detail="Telegram account is already linked")

    account.telegram_id = payload.id
    account.telegram_username = payload.username
    db.commit()
    db.refresh(account)
    return _to_customer_out(account)


@router.post("/telegram/unlink", response_model=CustomerOut)
def unlink_telegram(
    account: CustomerAccount = Depends(get_current_customer),
    db: Session = Depends(get_db),
    _origin: None = Depends(require_trusted_origin),
):
    account.telegram_id = None
    account.telegram_username = None
    db.commit()
    db.refresh(account)
    return _to_customer_out(account)


@router.post("/telegram/login", response_model=CustomerOut)
def telegram_login(
    payload: TelegramAuthIn,
    response: Response,
    db: Session = Depends(get_db),
    _origin: None = Depends(require_trusted_origin),
):
    _verify_telegram_auth(payload)
    account = db.scalar(
        select(CustomerAccount).where(CustomerAccount.telegram_id == payload.id)
    )
    if account is None:
        raise HTTPException(status_code=401, detail="Telegram account is not linked")
    if not account.is_email_verified:
        raise HTTPException(status_code=403, detail="Verify your email before signing in")
    _create_customer_session(account, response, db)
    return _to_customer_out(account)


def require_verified_customer(
    account: CustomerAccount = Depends(get_current_customer),
) -> CustomerAccount:
    if not account.is_email_verified:
        raise HTTPException(status_code=403, detail="Verify your email before checkout")
    return account


@router.get("/me", response_model=CustomerOut)
def get_me(account: CustomerAccount = Depends(get_current_customer)):
    return _to_customer_out(account)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    _origin: None = Depends(require_trusted_origin),
):
    cookie_name, secure, same_site, _ = _cookie_settings()
    raw_token = request.cookies.get(cookie_name)
    if raw_token:
        db.execute(
            delete(AuthSession).where(
                AuthSession.token_hash == _hash_token(raw_token)
            )
        )
        db.commit()
    response.delete_cookie(
        key=cookie_name,
        path="/",
        httponly=True,
        secure=secure,
        samesite=same_site,
    )
    response.status_code = status.HTTP_204_NO_CONTENT
    return response
