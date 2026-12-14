"""Username + password login for the Rytail billing dashboard.

* Users live in a SQL database (`[auth] database_url` in Streamlit secrets: a free hosted Postgres such as Neon,
  because Streamlit Community Cloud wipes local files on restart). Locally a SQLite file is used.
* Passwords are hashed with scrypt (stdlib) and a random salt; they are never stored or logged in plain text.
* 5 wrong passwords lock the account for 15 minutes.
* "Forgot password" and new-user invitations e-mail a one-time link (token stored only as a SHA-256 hash,
  valid 30 minutes / 48 hours, single use). The reply never reveals whether an account exists.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import smtplib
import ssl
import time
from dataclasses import dataclass
from email.message import EmailMessage
from html import escape
from typing import Any

import sqlalchemy as sa

MIN_PASSWORD = 10
MAX_FAILED = 5
LOCK_SECONDS = 15 * 60
RESET_TTL = 30 * 60
INVITE_TTL = 48 * 3600
USERNAME_RE = re.compile(r"^[a-z0-9._-]{3,32}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SCRYPT = {"n": 2**14, "r": 8, "p": 1}

metadata = sa.MetaData()
users = sa.Table(
    "billing_users", metadata,
    sa.Column("username", sa.String(32), primary_key=True),
    sa.Column("email", sa.String(254), nullable=True, unique=True),   # optional (NULL = no e-mail)
    sa.Column("password_hash", sa.String(255)),            # NULL until the user sets one
    sa.Column("is_admin", sa.Boolean, nullable=False, default=False),
    sa.Column("failed_attempts", sa.Integer, nullable=False, default=0),
    sa.Column("locked_until", sa.Float),                     # epoch seconds
    sa.Column("created_at", sa.Float, nullable=False),
    sa.Column("last_login", sa.Float),
)
tokens = sa.Table(
    "billing_tokens", metadata,
    sa.Column("token_hash", sa.String(64), primary_key=True),
    sa.Column("username", sa.String(32), nullable=False),
    sa.Column("purpose", sa.String(16), nullable=False),     # reset | invite
    sa.Column("expires_at", sa.Float, nullable=False),
    sa.Column("used_at", sa.Float),
)


class AuthError(ValueError):
    """A message that is safe to show to the user."""


# ----------------------------------------------------------------------------- passwords
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, dklen=32, **SCRYPT)
    return f"scrypt${SCRYPT['n']}${SCRYPT['r']}${SCRYPT['p']}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        algo, n, r, p, salt, digest = stored.split("$")
        if algo != "scrypt":
            return False
        calc = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), dklen=len(digest) // 2,
                              n=int(n), r=int(r), p=int(p))
        return hmac.compare_digest(calc.hex(), digest)
    except (ValueError, TypeError):
        return False


_DUMMY_HASH = hash_password(secrets.token_hex(8))


def check_password_rules(password: str, username: str = "") -> None:
    if len(password) < MIN_PASSWORD:
        raise AuthError(f"Use at least {MIN_PASSWORD} characters.")
    if username and username.lower() in password.lower():
        raise AuthError("The password must not contain the username.")
    if password.isdigit() or password.isalpha():
        raise AuthError("Mix letters with numbers or symbols.")


def _token_hash(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def normalise_db_url(url: str) -> str:
    """Accept the postgres:// form that hosted providers show."""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    return url


# ----------------------------------------------------------------------------- store
@dataclass
class User:
    username: str
    email: str | None
    is_admin: bool
    has_password: bool
    last_login: float | None


class AuthStore:
    def __init__(self, url: str):
        self.engine = sa.create_engine(normalise_db_url(url), pool_pre_ping=True, future=True)
        metadata.create_all(self.engine)

    # -- users
    def _row(self, conn, login: str):
        login = (login or "").strip().lower()
        return conn.execute(sa.select(users).where(
            sa.or_(sa.func.lower(users.c.username) == login, sa.func.lower(users.c.email) == login))).mappings().first()

    @staticmethod
    def _user(row) -> User:
        return User(row["username"], row["email"], bool(row["is_admin"]), bool(row["password_hash"]), row["last_login"])

    def get_user(self, login: str) -> User | None:
        with self.engine.connect() as conn:
            row = self._row(conn, login)
        return self._user(row) if row else None

    def user_count(self) -> int:
        with self.engine.connect() as conn:
            return int(conn.execute(sa.select(sa.func.count()).select_from(users)).scalar_one())

    def list_users(self) -> list[User]:
        with self.engine.connect() as conn:
            rows = conn.execute(sa.select(users).order_by(users.c.username)).mappings().all()
        return [self._user(r) for r in rows]

    def create_user(self, username: str, email: str | None = None, is_admin: bool = False,
                    password: str | None = None) -> User:
        """E-mail is optional (needed only for e-mailed reset links and invitations)."""
        username = (username or "").strip().lower()
        email = (email or "").strip().lower() or None
        if not USERNAME_RE.match(username):
            raise AuthError("Username: 3–32 characters, letters, numbers, dot, dash or underscore.")
        if email and not EMAIL_RE.match(email):
            raise AuthError("Enter a valid e-mail address, or leave it empty.")
        if password is not None:
            check_password_rules(password, username)
        with self.engine.begin() as conn:
            if self._row(conn, username) or (email and self._row(conn, email)):
                raise AuthError("That username or e-mail is already in use.")
            conn.execute(users.insert().values(
                username=username, email=email, is_admin=is_admin, failed_attempts=0, created_at=time.time(),
                password_hash=hash_password(password) if password else None))
        return User(username, email, is_admin, bool(password), None)

    def delete_user(self, username: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(users.delete().where(users.c.username == username))
            conn.execute(tokens.delete().where(tokens.c.username == username))

    def set_admin(self, username: str, is_admin: bool) -> None:
        with self.engine.begin() as conn:
            conn.execute(users.update().where(users.c.username == username).values(is_admin=is_admin))

    def admin_count(self) -> int:
        with self.engine.connect() as conn:
            return int(conn.execute(sa.select(sa.func.count()).select_from(users).where(users.c.is_admin)).scalar_one())

    def ensure_admin(self, username: str, email: str | None = None, password: str | None = None) -> bool:
        """First start: create the admin from secrets. With `password` (no-e-mail setup) the admin can sign in
        straight away; without it they use 'Forgot password'. An existing admin who still has no password gets
        `password` too. Returns True if anything changed."""
        if not username:
            return False
        if self.user_count() == 0:
            self.create_user(username, email, is_admin=True, password=password or None)
            return True
        user = self.get_user(username)
        if password and user is not None and not user.has_password:
            self.set_password(user.username, password)
            return True
        return False

    def ensure_user(self, username: str, password: str, is_admin: bool = False) -> bool:
        """Create a user listed in secrets if missing (keeps users across restarts without a database).
        An existing user is left as is."""
        if self.get_user(username) is not None:
            return False
        self.create_user(username, None, is_admin=is_admin, password=password)
        return True

    # -- login
    def authenticate(self, login: str, password: str, now: float | None = None) -> User:
        now = now or time.time()
        error = ""
        with self.engine.begin() as conn:       # commit counter updates BEFORE raising
            row = self._row(conn, login)
            if row is None:
                verify_password(password, _DUMMY_HASH)      # same work as a real check
                error = "Wrong username or password."
            elif row["locked_until"] and row["locked_until"] > now:
                mins = max(1, int((row["locked_until"] - now) // 60) + 1)
                error = (f"Too many attempts. Try again in {mins} minute{'s' if mins != 1 else ''}, "
                         "or use Forgot password.")
            elif not verify_password(password, row["password_hash"]):
                failed = (row["failed_attempts"] or 0) + 1
                values: dict[str, Any] = {"failed_attempts": failed}
                if failed >= MAX_FAILED:
                    values = {"failed_attempts": 0, "locked_until": now + LOCK_SECONDS}
                conn.execute(users.update().where(users.c.username == row["username"]).values(**values))
                error = ("No password is set for this account yet. Use Forgot password to set one."
                         if not row["password_hash"] else "Wrong username or password.")
            else:
                conn.execute(users.update().where(users.c.username == row["username"]).values(
                    failed_attempts=0, locked_until=None, last_login=now))
        if error:
            raise AuthError(error)
        return self._user({**row, "last_login": now})

    def set_password(self, username: str, password: str) -> None:
        check_password_rules(password, username)
        with self.engine.begin() as conn:
            conn.execute(users.update().where(users.c.username == username).values(
                password_hash=hash_password(password), failed_attempts=0, locked_until=None))

    def change_password(self, username: str, current: str, new: str) -> None:
        with self.engine.connect() as conn:
            row = self._row(conn, username)
        if row is None or not verify_password(current, row["password_hash"]):
            raise AuthError("The current password is wrong.")
        self.set_password(username, new)

    # -- one-time links
    def create_token(self, username: str, purpose: str = "reset", now: float | None = None) -> str:
        now = now or time.time()
        raw = secrets.token_urlsafe(32)
        ttl = INVITE_TTL if purpose == "invite" else RESET_TTL
        with self.engine.begin() as conn:
            conn.execute(tokens.delete().where(sa.and_(tokens.c.username == username, tokens.c.used_at.is_(None))))
            conn.execute(tokens.insert().values(token_hash=_token_hash(raw), username=username, purpose=purpose,
                                                expires_at=now + ttl))
        return raw

    def check_token(self, raw: str, now: float | None = None) -> str | None:
        now = now or time.time()
        with self.engine.connect() as conn:
            row = conn.execute(sa.select(tokens).where(tokens.c.token_hash == _token_hash(raw or ""))).mappings().first()
        if not row or row["used_at"] or row["expires_at"] < now:
            return None
        return row["username"]

    def reset_with_token(self, raw: str, password: str, now: float | None = None) -> str:
        now = now or time.time()
        username = self.check_token(raw, now)
        if not username:
            raise AuthError("This link has expired or was already used. Request a new one.")
        self.set_password(username, password)
        with self.engine.begin() as conn:
            conn.execute(tokens.update().where(tokens.c.token_hash == _token_hash(raw)).values(used_at=now))
        return username


# ----------------------------------------------------------------------------- e-mail
@dataclass
class SmtpConfig:
    host: str
    port: int = 587
    username: str = ""
    password: str = ""
    from_email: str = ""
    security: str = "starttls"      # starttls | ssl | none

    @classmethod
    def from_secrets(cls, cfg: dict | None) -> "SmtpConfig | None":
        if not cfg or not cfg.get("host"):
            return None
        return cls(host=str(cfg["host"]), port=int(cfg.get("port", 587)), username=str(cfg.get("username", "")),
                   password=str(cfg.get("password", "")),
                   from_email=str(cfg.get("from_email") or cfg.get("username") or ""),
                   security=str(cfg.get("security", "starttls")).lower())


def send_email(cfg: SmtpConfig, to: str, subject: str, text: str, html: str) -> None:
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, cfg.from_email, to
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    ctx = ssl.create_default_context()
    try:
        if cfg.security == "ssl":
            with smtplib.SMTP_SSL(cfg.host, cfg.port, context=ctx, timeout=20) as s:
                if cfg.username:
                    s.login(cfg.username, cfg.password)
                s.send_message(msg)
        else:
            with smtplib.SMTP(cfg.host, cfg.port, timeout=20) as s:
                if cfg.security == "starttls":
                    s.starttls(context=ctx)
                if cfg.username:
                    s.login(cfg.username, cfg.password)
                s.send_message(msg)
    except Exception as exc:  # never include the SMTP password or server reply in UI text
        raise AuthError(f"The e-mail could not be sent ({type(exc).__name__}). Check the [smtp] settings.") from None


def link_email(purpose: str, username: str, link: str, app_name: str = "Rytail Billing") -> tuple[str, str, str]:
    """(subject, text, html) for a reset or invitation e-mail."""
    if purpose == "invite":
        subject = f"{app_name}: set your password"
        lead = f"An account was created for you on {app_name} (username: {username}). Set your password:"
        valid = "This link works once and expires in 48 hours."
        button = "Set password"
    else:
        subject = f"{app_name}: reset your password"
        lead = f"Someone asked to reset the password for {username} on {app_name}. To choose a new password:"
        valid = "This link works once and expires in 30 minutes. If you did not ask for this, ignore this e-mail."
        button = "Reset password"
    text = f"{lead}\n\n{link}\n\n{valid}\n"
    html = (f"<div style='font-family:Segoe UI,Arial,sans-serif;max-width:520px;color:#111827'>"
            f"<h2 style='color:#4c1d95'>{escape(app_name)}</h2><p>{escape(lead)}</p>"
            f"<p><a href='{escape(link)}' style='background:#6d28d9;color:#fff;padding:10px 18px;border-radius:8px;"
            f"text-decoration:none;font-weight:600'>{button}</a></p>"
            f"<p style='color:#6b7280;font-size:13px'>{escape(valid)}<br>Or paste this link: {escape(link)}</p></div>")
    return subject, text, html


def request_reset(store: AuthStore, smtp: SmtpConfig | None, login: str, app_url: str) -> None:
    """Send a reset link if the account exists. Silent otherwise (no account enumeration)."""
    if smtp is None or not app_url:      # checked first, so the reply never depends on the account existing
        raise AuthError("Password reset e-mail is not set up yet. Ask your administrator.")
    user = store.get_user(login)
    if not user or not user.email:          # no account / no e-mail on file: same silent answer
        return
    raw = store.create_token(user.username, "reset")
    subject, text, html = link_email("reset", user.username, f"{app_url.rstrip('/')}/?reset={raw}")
    send_email(smtp, user.email, subject, text, html)


def invite_user(store: AuthStore, smtp: SmtpConfig | None, username: str, email: str, is_admin: bool,
                app_url: str) -> User:
    if smtp is None or not app_url:
        raise AuthError("Set up [smtp] and app_url in secrets first: new users get their password link by e-mail.")
    if not (email or "").strip():
        raise AuthError("An e-mail address is needed to send the invitation.")
    user = store.create_user(username, email, is_admin=is_admin)
    raw = store.create_token(user.username, "invite")
    subject, text, html = link_email("invite", user.username, f"{app_url.rstrip('/')}/?reset={raw}")
    try:
        send_email(smtp, user.email, subject, text, html)
    except AuthError:
        store.delete_user(user.username)
        raise
    return user
