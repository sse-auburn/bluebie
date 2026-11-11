"""Saved analyses, recounting at thresholds, permissions and statistics."""

import numpy as np

from bluebie import analyses, auth

PW = "correct-horse-9"


def user(email="a@x.org", role="user"):
    u = auth.create_user(auth.SYSTEM, email, PW, role=role, must_change_password=False)
    return auth.Actor.from_user(u)


def raw():
    # 3 immature (0.9, 0.5, 0.2) + 2 mature (0.8, 0.3)
    return {
        "boxes": np.array([[0, 0, 10, 10]] * 5, np.float32),
        "scores": np.array([0.9, 0.5, 0.2, 0.8, 0.3], np.float32),
        "labels": np.array([0, 0, 0, 1, 1]),
    }


def save(actor, name="img.jpg"):
    return analyses.save(actor, name, 4000, 3000, 2.5, raw(), b"\xff\xd8jpeg", 0.18)


def test_save_and_recount_at_any_threshold():
    a = user()
    save(a)
    [row] = analyses.list_analyses(a.id)
    assert analyses.counts_at(row.raw, 0.40) == (2, 1)
    assert analyses.counts_at(row.raw, 0.05) == (3, 2)
    assert analyses.counts_at(row.raw, 0.85) == (1, 0)
    csv = analyses.to_csv_rows([row], 0.40)[0]
    assert (csv["Immature"], csv["Mature"], csv["Total"]) == (2, 1, 3)


def test_users_only_see_and_delete_their_own():
    a, b = user("a@x.org"), user("b@x.org")
    ida, idb = save(a), save(b)
    assert [r.id for r in analyses.list_analyses(a.id)] == [ida]
    assert analyses.get_preview(idb, a.id) is None
    assert analyses.delete_analyses(a, [idb], is_admin=False) == 0
    assert len(analyses.list_analyses(None)) == 2


def test_admin_can_delete_any():
    a, admin = user("a@x.org"), user("boss@x.org", "admin")
    ida = save(a)
    assert analyses.delete_analyses(admin, [ida], is_admin=True) == 1
    assert analyses.list_analyses(None) == []


def test_history_survives_user_deletion():
    admin, a = user("boss@x.org", "admin"), user("a@x.org")
    save(a)
    auth.delete_user(admin, a.id)
    [row] = analyses.list_analyses(None)
    assert row.user_email == "a@x.org"


def test_usage_stats():
    a, b = user("a@x.org"), user("b@x.org")
    save(a); save(a); save(b)
    auth.authenticate("a@x.org", PW)
    s = analyses.usage_stats(30)
    assert sum(n for _, n, _, _ in s["per_day"]) == 3
    assert s["active_users"] == 2
    assert s["top_users"][0][0] == "a@x.org" and s["top_users"][0][1] == 2
    assert any(act == "login" for _, act, _ in s["logins"])
    assert s["all_time_analyses"] == 3
