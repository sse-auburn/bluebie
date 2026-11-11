"""Auth rules, run against a throwaway SQLite database."""

from datetime import timedelta

import pytest

from bluebie import auth, db

PW = "correct-horse-9"


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    db.get_engine.cache_clear()
    db.get_sessionmaker.cache_clear()
    db.init_db(retries=1)
    yield
    db.get_engine().dispose()
    db.get_engine.cache_clear()
    db.get_sessionmaker.cache_clear()


def make(email="a@x.org", role="user", **kw):
    return auth.create_user(auth.SYSTEM, email, PW, role=role, must_change_password=False, **kw)


def actor(u):
    return auth.Actor.from_user(u)


def test_login_success_is_case_insensitive_and_logged():
    make("Alice@X.org")
    u = auth.authenticate("  alice@x.ORG ", PW)
    assert u.email == "alice@x.org" and u.last_login_at is not None
    assert auth.recent_activity(action="login")[0].actor == "alice@x.org"


def test_password_is_hashed():
    u = make()
    assert PW not in u.password_hash and u.password_hash.startswith("$argon2")


def test_wrong_password_and_unknown_user_give_same_error():
    make()
    with pytest.raises(auth.AuthError) as e1:
        auth.authenticate("a@x.org", "nope-nope-1")
    with pytest.raises(auth.AuthError) as e2:
        auth.authenticate("ghost@x.org", "nope-nope-1")
    assert str(e1.value) == str(e2.value) == auth.GENERIC_LOGIN_ERROR


def test_lockout_after_repeated_failures_and_unlock():
    u = make()
    for _ in range(auth.MAX_FAILED_ATTEMPTS):
        with pytest.raises(auth.AuthError):
            auth.authenticate("a@x.org", "wrong-pass-1")
    with pytest.raises(auth.AuthError, match="Too many failed attempts"):
        auth.authenticate("a@x.org", PW)  # even the right password is refused
    auth.unlock_user(auth.SYSTEM, u.id)
    assert auth.authenticate("a@x.org", PW).id == u.id


def test_lock_expires(monkeypatch):
    make()
    for _ in range(auth.MAX_FAILED_ATTEMPTS):
        with pytest.raises(auth.AuthError):
            auth.authenticate("a@x.org", "wrong-pass-1")
    later = db.utcnow() + timedelta(minutes=auth.LOCKOUT_MINUTES + 1)
    monkeypatch.setattr(auth, "utcnow", lambda: later)
    assert auth.authenticate("a@x.org", PW)


def test_disabled_account_cannot_sign_in():
    admin = make("admin@x.org", "admin")
    u = make()
    auth.update_user(actor(admin), u.id, is_active=False)
    with pytest.raises(auth.AuthError, match="disabled"):
        auth.authenticate("a@x.org", PW)


@pytest.mark.parametrize("pw", ["short1", "onlyletterslong", "12345678901", "a@x.org-123"])
def test_weak_passwords_rejected(pw):
    with pytest.raises(auth.AuthError):
        auth.create_user(auth.SYSTEM, "a@x.org", pw)


def test_duplicate_email_rejected():
    make()
    with pytest.raises(auth.AuthError, match="already exists"):
        make("A@X.org")


def test_last_admin_is_protected():
    admin = make("admin@x.org", "admin")
    other = make("other@x.org")
    # cannot act on self
    with pytest.raises(auth.AuthError):
        auth.update_user(actor(admin), admin.id, role="user")
    with pytest.raises(auth.AuthError):
        auth.delete_user(actor(admin), admin.id)
    # nobody else (e.g. CLI) can remove the last admin either
    with pytest.raises(auth.AuthError, match="last active administrator"):
        auth.update_user(auth.SYSTEM, admin.id, is_active=False)
    # with a second admin, demotion works
    auth.update_user(actor(admin), other.id, role="admin")
    auth.update_user(actor(admin), other.id, role="user")
    assert auth.active_admin_count() == 1


def test_change_own_password_and_fingerprint_changes():
    u = make()
    fp = auth.password_fingerprint(u)
    with pytest.raises(auth.AuthError, match="Current password"):
        auth.change_own_password(u.id, "bad-guess-1", "new-pass-123")
    u2 = auth.change_own_password(u.id, PW, "new-pass-123")
    assert auth.password_fingerprint(u2) != fp and not u2.must_change_password
    assert auth.authenticate("a@x.org", "new-pass-123")


def test_admin_reset_forces_change():
    admin = make("admin@x.org", "admin")
    u = make()
    tmp = auth.generate_temp_password()
    auth.admin_set_password(actor(admin), u.id, tmp)
    assert auth.authenticate("a@x.org", tmp).must_change_password


def test_delete_keeps_audit_trail():
    admin = make("admin@x.org", "admin")
    u = make()
    auth.delete_user(actor(admin), u.id)
    assert auth.get_user(u.id) is None
    entries = auth.recent_activity(search="a@x.org")
    assert {"user_created", "user_deleted"} <= {e.action for e in entries}
