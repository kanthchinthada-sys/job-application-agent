"""A copy on the internet: sign-up needs a one-time invite from an admin, and every database is backed up daily."""

import sqlite3
from datetime import date

from fastapi.testclient import TestClient

from app import backups
from app.api import create_app
from tests.conftest import FakeLLM


def _app(tmp_path, signup="invite", admins=("owner.fictional",)):
    return create_app(tmp_path / "job_agent.db", llm=FakeLLM(), accounts=True, signup=signup, admins=admins)


def _register(c, name, invite="", password="correct horse 1"):
    return c.post("/auth/register", json={"username": name, "password": password, "invite": invite})


def _owner(tmp_path):
    app = _app(tmp_path)
    code = app.state.accounts.create_invite("me")            # the first one: python -m app.accounts invite
    c = TestClient(app)
    assert _register(c, "owner.fictional", code).status_code == 200
    return app, c


def test_without_an_invite_nobody_can_create_an_account(tmp_path):
    c = TestClient(_app(tmp_path))
    r = _register(c, "stranger.fictional")
    assert r.status_code == 403 and "invite" in r.json()["detail"]
    assert _register(c, "stranger.fictional", "AAAA-BBBB-CCCC").status_code == 403
    assert c.get("/auth/me").status_code == 401
    assert "const INVITE_ONLY = true" in c.get("/login").text


def test_an_invite_works_once_and_only_the_admin_can_make_one(tmp_path):
    app, owner = _owner(tmp_path)
    assert owner.get("/auth/me").json()["is_admin"] is True
    made = owner.post("/auth/invites", json={"note": "Sam"}).json()
    assert made["link"] == f"/login?invite={made['code']}"

    friend = TestClient(app)
    assert _register(friend, "sam.fictional", made["code"].lower().replace("-", " ")).status_code == 200
    assert friend.get("/auth/me").json()["is_admin"] is False
    assert friend.post("/auth/invites", json={}).status_code == 403
    assert friend.get("/auth/invites").status_code == 403

    again = TestClient(app)
    assert _register(again, "other.fictional", made["code"]).status_code == 403
    listed = owner.get("/auth/invites").json()["invites"]
    assert [(i["note"], i["used_by"]) for i in listed] == [("Sam", "sam.fictional"), ("me", "owner.fictional")]
    assert "code" not in listed[0]
    stored = sqlite3.connect(tmp_path / "accounts.db").execute("SELECT group_concat(code_hash) FROM invites").fetchone()[0]
    assert made["code"].replace("-", "") not in stored


def test_an_unused_invite_can_be_cancelled(tmp_path):
    app, owner = _owner(tmp_path)
    code = owner.post("/auth/invites", json={"note": "Kim"}).json()["code"]
    invite_id = owner.get("/auth/invites").json()["invites"][0]["id"]
    assert owner.delete(f"/auth/invites/{invite_id}").json() == {"revoked": True}
    assert _register(TestClient(app), "kim.fictional", code).status_code == 403


def test_a_wrong_invite_does_not_use_up_the_username_and_a_taken_name_keeps_the_invite(tmp_path):
    app, owner = _owner(tmp_path)
    code = owner.post("/auth/invites", json={}).json()["code"]
    c = TestClient(app)
    assert _register(c, "owner.fictional", code).status_code == 400          # name taken: invite not used up
    assert _register(c, "new.fictional", code).status_code == 200


def test_open_signup_still_works_on_your_own_computer(tmp_path):
    c = TestClient(_app(tmp_path, signup="open", admins=()))
    assert _register(c, "local.fictional").status_code == 200
    assert c.get("/auth/me").json()["invite_only"] is False
    assert c.get("/auth/invites").status_code == 403


def test_the_home_screen_icon_and_manifest_are_reachable_before_sign_in(tmp_path):
    from app.accounts import OPEN_PATHS
    assert {"/ui/manifest.webmanifest", "/ui/icons/apple-touch-icon.png"} <= OPEN_PATHS
    page = TestClient(_app(tmp_path)).get("/login").text
    assert 'rel="manifest"' in page and 'rel="apple-touch-icon"' in page


def test_daily_backup_copies_every_database_once_a_day_and_keeps_two_weeks(tmp_path):
    app, owner = _owner(tmp_path)
    owner.get("/auth/me")
    made = backups.backup_now(tmp_path, date(2026, 11, 1))
    assert (made / "accounts.db").exists() and (made / "users" / "1" / "job_agent.db").exists()
    users = sqlite3.connect(made / "accounts.db").execute("SELECT username FROM users").fetchall()
    assert users == [("owner.fictional",)]
    assert backups.backup_now(tmp_path, date(2026, 11, 1)) is None          # once per day
    for day in range(2, 20):
        backups.backup_now(tmp_path, date(2026, 11, day))
    kept = sorted(p.name for p in (tmp_path / "backups").iterdir())
    assert len(kept) == backups.KEEP_DAYS and kept[-1] == "2026-11-19"
