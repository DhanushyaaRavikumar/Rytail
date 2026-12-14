"""Login store (costgov/auth.py): hashing, lockout, one-time links, e-mail, no enumeration."""
from __future__ import annotations

import pytest

from costgov import auth as au


@pytest.fixture
def store(tmp_path):
    s = au.AuthStore(f"sqlite:///{(tmp_path / 'u.db').as_posix()}")
    s.create_user("alice", "Alice@Example.com", password="Wonder-land-1234")
    return s


SMTP = au.SmtpConfig(host="smtp.example.com", username="u", password="SMTP-PW", from_email="b@example.com")


def test_hash_is_salted_and_verifies():
    h1, h2 = au.hash_password("Secret-pass-1"), au.hash_password("Secret-pass-1")
    assert h1 != h2 and h1.startswith("scrypt$") and "Secret-pass-1" not in h1
    assert au.verify_password("Secret-pass-1", h1) and not au.verify_password("secret-pass-1", h1)
    assert not au.verify_password("x", None) and not au.verify_password("x", "garbage")


@pytest.mark.parametrize("pw,msg", [("short1!", "at least"), ("alice-is-great-1", "username"),
                                    ("onlyletterspassword", "Mix"), ("12345678901", "Mix")])
def test_password_rules(pw, msg):
    with pytest.raises(au.AuthError, match=msg):
        au.check_password_rules(pw, "alice")


def test_create_user_validation(store):
    for name, email in [("A!", "x@y.z"), ("bob", "not-an-email")]:
        with pytest.raises(au.AuthError):
            store.create_user(name, email)
    with pytest.raises(au.AuthError, match="already in use"):
        store.create_user("alice2", "alice@example.com")
    with pytest.raises(au.AuthError, match="already in use"):
        store.create_user("ALICE", "other@example.com")


def test_authenticate_by_username_or_email(store):
    assert store.authenticate("alice", "Wonder-land-1234").username == "alice"
    assert store.authenticate(" ALICE@example.COM ", "Wonder-land-1234").username == "alice"
    assert store.get_user("alice").last_login is not None
    with pytest.raises(au.AuthError, match="Wrong username or password"):
        store.authenticate("ghost", "whatever-123")


def test_lockout_and_reset_of_counter(store):
    t = 1_000_000.0
    for _ in range(4):
        with pytest.raises(au.AuthError, match="Wrong"):
            store.authenticate("alice", "bad-pass-123", now=t)
    store.authenticate("alice", "Wonder-land-1234", now=t)          # success resets the counter
    for _ in range(5):
        with pytest.raises(au.AuthError):
            store.authenticate("alice", "bad-pass-123", now=t)
    with pytest.raises(au.AuthError, match="Too many attempts"):
        store.authenticate("alice", "Wonder-land-1234", now=t + 60)
    assert store.authenticate("alice", "Wonder-land-1234", now=t + au.LOCK_SECONDS + 1).username == "alice"


def test_tokens_expire_and_are_single_use(store):
    t = 2_000_000.0
    raw = store.create_token("alice", "reset", now=t)
    assert store.check_token(raw, now=t + 10) == "alice"
    assert store.check_token(raw, now=t + au.RESET_TTL + 1) is None
    with pytest.raises(au.AuthError, match="expired"):
        store.reset_with_token(raw, "New-pass-12345", now=t + au.RESET_TTL + 1)
    store.reset_with_token(raw, "New-pass-12345", now=t + 20)
    with pytest.raises(au.AuthError, match="expired or was already used"):
        store.reset_with_token(raw, "Other-pass-12345", now=t + 30)
    assert store.authenticate("alice", "New-pass-12345").username == "alice"
    first = store.create_token("alice", now=t)
    second = store.create_token("alice", now=t)
    assert store.check_token(first, now=t) is None and store.check_token(second, now=t) == "alice"


def test_change_password_needs_current(store):
    with pytest.raises(au.AuthError, match="current password"):
        store.change_password("alice", "wrong", "Another-pass-1")
    store.change_password("alice", "Wonder-land-1234", "Another-pass-1")
    assert store.authenticate("alice", "Another-pass-1")


def test_request_reset_no_enumeration_and_config_check(store, monkeypatch):
    sent = []
    monkeypatch.setattr(au, "send_email", lambda cfg, to, s, text, html: sent.append((to, text)))
    au.request_reset(store, SMTP, "nobody", "https://app")
    assert sent == []
    au.request_reset(store, SMTP, "alice", "https://app/")
    assert sent[0][0] == "alice@example.com" and "https://app/?reset=" in sent[0][1]
    for smtp, url in [(None, "https://app"), (SMTP, "")]:
        with pytest.raises(au.AuthError, match="not set up"):
            au.request_reset(store, smtp, "nobody", url)     # same answer whether or not the account exists


def test_invite_creates_passwordless_user_and_rolls_back_on_mail_failure(store, monkeypatch):
    monkeypatch.setattr(au, "send_email", lambda *a: None)
    u = au.invite_user(store, SMTP, "bob", "bob@example.com", False, "https://app")
    assert not u.has_password
    with pytest.raises(au.AuthError, match="No password is set"):
        store.authenticate("bob", "anything-123")

    def fail(*a):
        raise au.AuthError("The e-mail could not be sent (SMTPException). Check the [smtp] settings.")
    monkeypatch.setattr(au, "send_email", fail)
    with pytest.raises(au.AuthError, match="could not be sent"):
        au.invite_user(store, SMTP, "carol", "carol@example.com", False, "https://app")
    assert store.get_user("carol") is None


def test_ensure_admin_only_on_empty_db(tmp_path):
    s = au.AuthStore(f"sqlite:///{(tmp_path / 'e.db').as_posix()}")
    assert s.ensure_admin("boss", "boss@example.com") is True
    assert s.get_user("boss").is_admin and not s.get_user("boss").has_password
    assert s.ensure_admin("other", "other@example.com") is False and s.user_count() == 1


def test_send_email_error_hides_password(monkeypatch):
    import smtplib

    class Boom:
        def __init__(self, *a, **k):
            raise smtplib.SMTPAuthenticationError(535, b"bad creds SMTP-PW")
    monkeypatch.setattr(smtplib, "SMTP", Boom)
    with pytest.raises(au.AuthError) as e:
        au.send_email(SMTP, "x@example.com", "s", "t", "<p>t</p>")
    assert "SMTP-PW" not in str(e.value)


def test_postgres_url_normalised():
    assert au.normalise_db_url("postgres://u:p@h/db") == "postgresql://u:p@h/db"
    assert au.normalise_db_url("postgresql://u:p@h/db") == "postgresql://u:p@h/db"


def test_users_without_email(tmp_path):
    s = au.AuthStore(f"sqlite:///{(tmp_path / 'ne.db').as_posix()}")
    assert s.ensure_admin("Admin", None, "Purple-river-123")
    s.create_user("bob", None, password="Green-mango-456")
    s.create_user("carol", "", password="Green-mango-789")          # two users without e-mail
    assert s.authenticate("ADMIN", "Purple-river-123").username == "admin"
    assert s.get_user("bob").email is None
    au.request_reset(s, SMTP, "bob", "https://app")                 # no e-mail: silent, no error
    with pytest.raises(au.AuthError, match="e-mail address is needed"):
        au.invite_user(s, SMTP, "dave", "", False, "https://app")
