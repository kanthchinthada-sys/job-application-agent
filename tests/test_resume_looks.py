"""Every account's résumé has its own design; the words and their order never change. FICTIONAL."""

import re
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app import database, repository, resume_looks
from app.final_check import page_text
from app.resume_render import render, render_letter
from tests.test_accounts import _app, _sign_up, _workspace_with_letter
from tests.test_layout import big_resume


BULLETS = resume_looks.AXES.index(resume_looks.BULLETS)           # only four plain styles


def _parts(look):
    return look.split("/")


def _look_of(app, user_id):
    with closing(database.connect(app.state.accounts.root / "users" / str(user_id) / "job_agent.db")) as conn:
        return resume_looks.current(conn)


@pytest.mark.parametrize("start", [1, 7, 103, resume_looks.COUNT - 2])
def test_any_five_neighbouring_looks_differ_in_every_way(start):
    five = [_parts(resume_looks.at(start + i)) for i in range(5)]
    assert all(len(set(choices)) == 5 for axis, choices in enumerate(zip(*five)) if axis != BULLETS)
    assert all(a != b for a, b in zip(five, five[1:]))


def test_every_look_is_different():
    assert len({resume_looks.at(i) for i in range(resume_looks.COUNT)}) == resume_looks.COUNT


def test_five_accounts_get_five_looks_and_keep_them_after_a_restart(tmp_path):
    app = _app(tmp_path)
    for name in ("ann", "ben", "cat", "dan", "eve"):
        with TestClient(app) as c:
            _sign_up(c, f"{name}.fictional")
            assert (tmp_path / "users").exists()                  # assigned by signing up, before anything else
    looks = [_look_of(app, i) for i in range(1, 6)]
    assert all(len(set(choices)) == 5 for axis, choices in enumerate(zip(*map(_parts, looks))) if axis != BULLETS)
    again = _app(tmp_path)
    for user in range(1, 6):
        again.state.accounts.db_path(type("U", (), {"id": user})())
    assert [_look_of(again, i) for i in range(1, 6)] == looks


def test_separate_installations_start_at_different_looks(monkeypatch, tmp_path):
    starts = iter((5, 77, 200, 78))                               # each opening draws; only a workspace's first counts
    monkeypatch.setattr(resume_looks.secrets, "randbelow", lambda n: next(starts))
    paths = [tmp_path / "one.db", tmp_path / "two.db"]
    for path in paths:
        database.init_db(path)
        database.init_db(path)                                    # opening it again changes nothing
    seen = []
    for path in paths:
        with closing(database.connect(path)) as conn:
            seen.append(resume_looks.current(conn))
    assert seen == [resume_looks.at(6), resume_looks.at(201)]


def test_a_look_changes_the_design_and_never_the_text():
    resume = big_resume()
    original = render(resume, "SDET", "Example (fictional)")
    pages = []
    for number in range(8):                                       # every choice of every axis
        resume.look = resume_looks.at(number)
        pages.append(render(resume, "SDET", "Example (fictional)"))
    assert len(set(pages)) == 8 and pages[0] == original
    assert {page_text(p) for p in pages} == {page_text(original)}
    resume.look = "times/gone/plain"                              # a choice that no longer exists
    assert render(resume, "SDET", "Example (fictional)") == original


def test_every_format_is_black_on_white_with_readable_text():
    assert resume_looks.COUNT == 280
    for number in range(resume_looks.COUNT):
        css = resume_looks.css(resume_looks.at(number))
        assert set(re.findall(r"#[0-9a-fA-F]{3,8}", css)) <= {"#000"} and not re.search(r"background|rgb|(?<!-)color:", css)
        assert all(float(size) >= 10 for size in re.findall(r"font-size: ([\d.]+)pt", css))


def test_a_resume_made_in_colour_now_prints_in_black():
    resume = big_resume()
    resume.look = "georgia/bar/side/forest/disc/rail/panel"
    html = render(resume, "SDET", "Example (fictional)")
    assert "Georgia" in html and "border-left: 8px solid #000" in html and "#1e4d38" not in html


def test_the_page_estimate_knows_wider_typefaces():
    from app import layout
    resume = big_resume(roles=(2,), project=1, groups=1)
    resume.summary = "Fictional summary sentence. " * 150
    narrow = layout.estimate_lines(resume)
    resume.look = resume_looks.at(1)
    assert narrow < layout.estimate_lines(resume) < narrow * 1.12


def test_a_new_resume_and_its_letter_share_the_look_and_older_ones_keep_theirs(tmp_path):
    from app.tailoring import TailoredResume
    from tests.conftest import FakeLLM
    llm = FakeLLM()
    app = _app(tmp_path, llm)
    with TestClient(app) as c:
        _sign_up(c, "ann.fictional")
        _, app_id, letter = _workspace_with_letter(c, "Alpha Corp (fictional)", llm)
        mine = _look_of(app, 1)
        style = lambda html: re.search(r"<style>(.*?)</style>", html, re.S)[1]
        as_look = lambda look: style(render_letter("x", "n", {}, "j", "c", look=look))
        assert style(c.get(f"/documents/{letter}/print").text) == as_look(mine)
        old = big_resume()
        with closing(database.connect(tmp_path / "users" / "1" / "job_agent.db")) as conn:
            repository.add_document(conn, app_id, "resume", "", old.model_dump_json(exclude={"look"}), "ai", None, {})
            conn.commit()
        assert style(c.get(f"/documents/{letter}/print").text) == as_look(None)
        llm.answer = {}
        doc = c.post(f"/applications/{app_id}/drafts", json={"kind": "resume"}).raise_for_status().json()
        assert TailoredResume.model_validate_json(doc["content"]).look == mine
        assert style(c.get(f"/documents/{letter}/print").text) == as_look(mine)
        edited = c.post(f"/documents/{doc['id']}/versions", json={"content": doc["content"]}).raise_for_status().json()
        assert TailoredResume.model_validate_json(edited["content"]).look == mine
