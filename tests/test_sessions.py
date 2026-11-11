"""Persistent sign-in sessions (cookie tokens)."""

from datetime import timedelta

from bluebie import auth, db, sessions

PW = "correct-horse-9"


def user(email="a@x.org", role="user"):
    return auth.create_user(auth.SYSTEM, email, PW, role=role, must_change_password=False)


def signed_in(u, remember=True):
    token, max_age = sessions.redeem_handoff(sessions.create_handoff(u, remember))
    return token, max_age


def test_handoff_is_one_time_and_gives_working_token():
    u = user()
    code = sessions.create_handoff(u, remember=True)
    token, max_age = sessions.redeem_handoff(code)
    assert max_age > 29 * 86400
    assert sessions.redeem_handoff(code) is None          # cannot be reused
    assert sessions.resolve_token(token).id == u.id
    assert sessions.resolve_token("forged-token") is None


def test_session_cookie_without_remember_is_browser_session():
    _, max_age = signed_in(user(), remember=False)
    assert max_age is None


def test_expired_handoff_rejected(monkeypatch):
    u = user()
    code = sessions.create_handoff(u, remember=False)
    later = db.utcnow() + timedelta(seconds=sessions.HANDOFF_SECONDS + 1)
    monkeypatch.setattr(sessions, "utcnow", lambda: later)
    assert sessions.redeem_handoff(code) is None


def test_tokens_stored_hashed():
    u = user()
    token, _ = signed_in(u)
    with db.get_sessionmaker()() as s:
        row = s.query(db.UserSession).one()
    assert token not in (row.token_hash or "") and len(row.token_hash) == 64


def test_password_change_ends_other_sessions_but_can_keep_current():
    u = user()
    mine, _ = signed_in(u)
    other, _ = signed_in(u)
    updated = auth.change_own_password(u.id, PW, "new-pass-123")
    sessions.refresh_fingerprint(mine, updated)
    assert sessions.resolve_token(mine) is not None
    assert sessions.resolve_token(other) is None


def test_admin_reset_and_deactivation_end_sessions():
    admin = user("admin@x.org", "admin")
    u = user()
    t1, _ = signed_in(u)
    auth.admin_set_password(auth.Actor.from_user(admin), u.id, auth.generate_temp_password())
    assert sessions.resolve_token(t1) is None
    t2, _ = signed_in(auth.get_user(u.id))
    auth.update_user(auth.Actor.from_user(admin), u.id, is_active=False)
    assert sessions.resolve_token(t2) is None


def test_idle_limit_applies_only_without_remember(monkeypatch):
    u = user()
    short, _ = signed_in(u, remember=False)
    long, _ = signed_in(u, remember=True)
    later = db.utcnow() + timedelta(minutes=sessions.IDLE_MINUTES + 5)
    monkeypatch.setattr(sessions, "utcnow", lambda: later)
    assert sessions.resolve_token(short) is None
    assert sessions.resolve_token(long) is not None


def test_revoke_and_revoke_all():
    u = user()
    a, _ = signed_in(u)
    b, _ = signed_in(u)
    c, _ = signed_in(u)
    sessions.revoke(a)
    assert sessions.resolve_token(a) is None
    assert sessions.active_session_counts()[u.id] == 2
    assert sessions.revoke_all(u.id, except_token=b) == 1
    assert sessions.resolve_token(b) and not sessions.resolve_token(c)


def test_deleting_user_removes_sessions():
    admin = user("admin@x.org", "admin")
    u = user()
    t, _ = signed_in(u)
    auth.delete_user(auth.Actor.from_user(admin), u.id)
    assert sessions.resolve_token(t) is None
    assert sessions.active_session_counts().get(u.id) is None
