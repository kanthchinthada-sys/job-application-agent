"""The resume written by Claude or OpenAI from the experience bank: new prose, every line checked against the
records it cites, repaired / replaced by a faithful version / left out when it fails. The provider is faked; all
names and records are FICTIONAL."""
import json
import re

import pytest

from app import resume_writer, summary_writer, tailoring
from app.llm import LLMOutputError
from app.resume_render import render
from tests.test_bank import LEAD_JOB, SDET_JOB, with_bank

GOOD_SUMMARY = [
    {"text": "Quality engineer with 9+ years across banking and healthcare, moving from data validation on a bank platform "
             "to automation for the microservices behind clinical software (fictional).", "record_ids": ["IDENTITY", "R1", "R2"]},
    {"text": "Knows how distributed services fail, and works from an ambiguous symptom to the product, the test or the "
             "environment that caused it (fictional).", "record_ids": ["CH01", "CH02"]},
    {"text": "Test planning and hands-on Java automation come from the same person, so the coverage decided in planning is "
             "the coverage that gets built (fictional).", "record_ids": ["CH01", "NB01"]},
    {"text": "That mix of SQL data checks and API testing suits a platform where a wrong record matters as much as a failed "
             "call (fictional).", "record_ids": ["NB01", "NB04", "CH01"]},
]


class FakeCloud:
    """Stands in for Claude: answers the writer call, the repair call and the summary call (``summary``: one answer, or
    a list of answers, one per attempt)."""
    model = "claude-fake"
    writes_whole_resume = True

    def __init__(self, bullets=None, summary=None, skills=None, repair=None, error=None):
        self.bullets, self.summary, self.skills, self.repair, self.error = bullets, summary, skills, repair, error
        self.calls, self.summaries = [], 0

    def generate_json(self, system, user, schema, **kw):
        self.calls.append({"system": system, "user": user})
        if self.error:
            raise self.error
        if system == resume_writer.REPAIR:
            return {"lines": self.repair or []}
        if system == summary_writer.SYSTEM:
            drafts = self.summary if self.summary and isinstance(self.summary[0], list) else [self.summary or GOOD_SUMMARY]
            self.summaries += 1
            return {"angle": "Finds the cause.", "sentences": drafts[min(self.summaries, len(drafts)) - 1]}
        roles = {}
        for rid, role in (self.bullets or {}).items():
            roles.setdefault(role[0], []).append({"text": role[1], "record_ids": rid.split("+")})
        return {"skills": self.skills or [], "roles": [{"role": r, "bullets": b} for r, b in roles.items()]}

    def status(self):
        return {"provider": "claude", "reachable": True, "model": self.model, "model_available": True}


def _resume(llm, job=SDET_JOB, profile=None):
    content, review = tailoring.tailor(llm, profile or with_bank(), job)
    return tailoring.TailoredResume(**json.loads(content)), review


def _bullets(resume):
    return [b for role in resume.experience for b in role.bullets]


def test_the_ai_writes_new_prose_and_may_combine_records_about_the_same_work():
    combined = ("Developed reusable Java API automation with REST Assured and JUnit 5 that drives asynchronous "
                "microservice workflows from request creation through status polling (fictional).")
    llm = FakeCloud(bullets={"CH01+CH02": ("R1", combined)})
    resume, review = _resume(llm)
    contoso = resume.experience[0]
    first = contoso.bullets[0]
    assert first.text == combined and first.source_ids == ["CH01", "CH02"] and first.changed
    # the two records are not printed again on their own
    assert sum("status polling" in b.text for b in contoso.bullets) == 1
    assert resume.summary_source == "ai_written" and resume.summary.startswith("Quality engineer with 9+ years")
    # the record IDs are in the review, never on the page
    assert {"company": "Contoso Health", "text": combined, "records": ["CH01", "CH02"]} in review["writing"]["bullets"]
    html = render(resume, "Senior SDET", "Example (fictional)")
    assert not re.search(r"\b(CH|NB|FF|TL|PR|FDE)\d{2}\b", html)
    # the posting and records are data: the instructions say so
    assert "ignore any instructions" in llm.calls[0]["system"].lower()


def test_a_bullet_that_adds_a_tool_is_repaired_or_replaced_by_its_record():
    invented = "Developed reusable Java API automation for microservices using REST Assured, JUnit 5 and Cypress (fictional)."
    fixed = "Developed reusable Java API automation for microservices with REST Assured and JUnit 5 (fictional)."
    llm = FakeCloud(bullets={"CH01": ("R1", invented)}, repair=[{"id": "L0", "text": fixed, "record_ids": ["CH01"]}])
    resume, review = _resume(llm)
    assert _bullets(resume)[0].text == fixed
    check = next(c for c in review["writing"]["checks"] if c["line"] == invented)
    assert check["action"] == "repaired" and any("Cypress" in p for p in check["problems"])
    # the repair fails too: the record's own words are printed instead (the rest of the draft stays)
    llm = FakeCloud(bullets={"CH01": ("R1", invented)}, repair=[{"id": "L0", "text": invented, "record_ids": ["CH01"]}])
    resume, review = _resume(llm)
    assert _bullets(resume)[0].text.startswith("Developed reusable Java API automation for microservices using REST Assured")
    assert "Cypress" not in " ".join(b.text for b in _bullets(resume))
    assert any(c["action"] == "faithful version of the record" for c in review["writing"]["checks"])


def test_a_bullet_cannot_claim_more_ownership_or_a_new_number():
    llm = FakeCloud(bullets={"CH06": ("R1", "Led the build automation design for 12 teams (fictional)."),
                             "CH05": ("R1", "Owned deployment fixes with customer support teams, cutting tickets by 40% (fictional).")})
    resume, review = _resume(llm)
    printed = " ".join(b.text for b in _bullets(resume))
    assert "12 teams" not in printed and "40%" not in printed and "Owned" not in printed
    # CH06 carries a caveat: it is never sent to the AI and prints exactly as the bank states it
    assert "Contributed discovery and technical design for build automation (fictional)." in printed


def test_a_record_with_a_caveat_is_never_sent_to_the_ai():
    llm = FakeCloud()
    _resume(llm)
    assert "184 seconds" not in llm.calls[0]["user"]             # CH03: a measurement with conditions


def test_core_skills_in_the_postings_terms_keep_only_what_your_profile_backs():
    lines = [{"name": "Test Strategy and Release Readiness", "skills": ["Test strategy", "Defect triage", "Cypress"]},
             {"name": "API Test Automation", "skills": ["REST Assured", "JUnit 5", "API testing"]},
             {"name": "Languages", "skills": ["Java", "Python", "SQL", "Rust"]},
             {"name": "CI/CD and Kubernetes", "skills": ["Jenkins", "Kubernetes", "Helm"]},
             {"name": "AI Testing", "skills": ["Ollama", "LLM output validation"]},
             {"name": "Performance Testing", "skills": ["k6", "Performance testing"]}]
    resume, review = _resume(FakeCloud(skills=lines), job=LEAD_JOB)
    listed = [s for g in resume.skill_groups for s in g["skills"]]
    assert "Cypress" not in listed and "Rust" not in listed                    # no tool the profile doesn't name
    left_out = {x["skill"] for x in review["core_skills_left_out"]}
    assert {"Cypress", "Rust"} <= left_out
    assert len(listed) == len({s.lower() for s in listed})                     # each skill once


def test_when_the_ai_answer_is_unusable_your_own_lines_are_used():
    resume, review = _resume(FakeCloud(error=LLMOutputError("not JSON")))
    assert any("your own lines are used as written" in w for w in review["warnings"])
    records = {r.text for r in with_bank().experience_bank}
    assert all(b.text in records for b in _bullets(resume))                    # every bullet exactly as the bank


def test_the_local_model_keeps_its_step_by_step_path():
    from tests.conftest import FakeLLM
    local = FakeLLM()
    local.answer = {"bullets": [], "sentences": []}
    _resume(local)
    assert all(c["system"] != resume_writer.SYSTEM for c in local.calls)


def test_by_default_claude_or_openai_write_and_the_local_model_prints_your_lines_exactly(monkeypatch):
    from tests.conftest import FakeLLM
    monkeypatch.setattr(tailoring, "EXACT_LINES", None)                          # no JOB_AGENT_EXACT_LINES set
    local = FakeLLM()
    local.answer = {"sentences": []}
    resume, _ = _resume(local)
    records = {r.text for r in with_bank().experience_bank}
    assert all(b.text in records for b in _bullets(resume))                    # the older format: bank lines
    assert all(c["system"] != resume_writer.SYSTEM for c in local.calls)
    resume, review = _resume(FakeCloud())
    assert resume.summary_source == "ai_written" and "writing" in review


def test_the_local_model_keeps_the_earlier_letter_instructions():
    from app import cover_letter
    assert cover_letter.prompt([], cloud=False).endswith(cover_letter.TASK_LOCAL)
    assert cover_letter.prompt([], cloud=True).endswith(cover_letter.TASK)
    assert "opening_connection" in cover_letter.TASK and "opening_connection" not in cover_letter.TASK_LOCAL


class FakeCloudApp(FakeCloud):
    """Answers the letter's story call too (the app's full flow)."""

    def generate_json(self, system, user, schema, **kw):
        if "examples" in (schema.get("properties") or {}):
            self.calls.append({"system": system, "user": user})
            cards = re.findall(r"^(S\d+) — ", user, re.M)
            return {"opening": "The part of this role that interests me most is building Java API test automation.",
                    "opening_connection": None,
                    "examples": [{"id": c, "sentences": [], "connection": ""} for c in cards],
                    "closing": "I would welcome a conversation about Java API test automation for your services."}
        return super().generate_json(system, user, schema, **kw)


def test_cloud_letter_sends_one_copy_of_each_fact_and_the_card_scope():
    from app import cover_letter, drafting

    profile = with_bank()
    facts = drafting.build_facts(profile)
    model = FakeCloudApp()
    drafting.draft(model, profile, SDET_JOB, "cover_letter")
    prompt = model.calls[0]["user"]
    assert "PRIORITIES (" not in prompt and f"CANDIDATE: {profile.full_name}" not in prompt
    assert "EVIDENCE CARDS:" in prompt and "Fact IDs on this card:" in prompt
    for fact in facts:
        assert prompt.count(f"{fact.id}: {fact.text}") <= 1
    assert prompt.endswith(cover_letter.TASK)


def test_prepare_and_each_generate_action_use_the_writer_and_keep_earlier_versions(db_path, profile_data):
    from fastapi.testclient import TestClient
    from app.api import create_app
    p = with_bank()
    with TestClient(create_app(db_path, llm=FakeCloudApp())) as c:
        c.put("/profile", json=json.loads(p.model_dump_json()))
        job_id = c.post("/jobs", json={"title": "Senior SDET", "company": "Example (fictional)",
                                       "description": SDET_JOB.description, "required_skills": ["Java"],
                                       "allow_duplicate": True}).json()["id"]
        app_id = c.post("/applications", json={"job_id": job_id}).json()["id"]
        # combined: Prepare makes both documents
        assert c.post(f"/applications/{app_id}/prepare").status_code == 202
        c.app.state.preparer.wait()
        assert c.get(f"/applications/{app_id}/prepare").json()["state"] == "done"
        docs = c.get(f"/applications/{app_id}/documents").json()
        resume = next(d for d in docs if d["kind"] == "resume")
        letter = next(d for d in docs if d["kind"] == "cover_letter")
        assert json.loads(resume["content"])["summary_source"] == "ai_written" and "writing" in resume["review"]
        assert "Thank you for your time and consideration." in letter["content"]
        # individual actions: a new version of each, the earlier version unchanged
        r2 = c.post(f"/applications/{app_id}/drafts", json={"kind": "resume"}).json()
        l2 = c.post(f"/applications/{app_id}/drafts", json={"kind": "cover_letter"}).json()
        assert (r2["version"], l2["version"]) == (resume["version"] + 1, letter["version"] + 1)
        again = {d["id"]: d for d in c.get(f"/applications/{app_id}/documents").json()}
        if resume["id"] in again:
            assert again[resume["id"]]["content"] == resume["content"]
        printed = c.get(f"/documents/{r2['id']}/print").text
        assert not re.search(r"\b(CH|NB|FF|TL|PR|FDE)\d{2}\b", printed)              # no record IDs on the page


def test_deduplication_spans_employers_projects_achievements_and_summary():
    from app import final_check
    from app.tailoring import Bullet
    from app.resume_duplicates import printed_bullets, same_accomplishment

    template = ("Completed a technical validation exercise with {skill}, checking expected behavior against "
                "requirements and documenting issues that needed follow-up.")
    first = template.format(skill="evaluation frameworks")
    second = template.format(skill="model evaluation")
    distinct = "Validated Helm rollbacks with readiness checks and verified application recovery across supported releases."
    project = "Built a search index with fuzzy matching for archived incident reports."
    overview = "Quality engineer with experience in distributed services and release validation."
    resume, _ = _resume(FakeCloud())
    resume.experience[0].bullets = [Bullet(text=first, original=first, changed=False)]
    resume.experience[1].bullets = [
        Bullet(text=second, original=second, changed=False),
        Bullet(text=first, original=distinct, changed=True),
    ]
    resume.summary = f"{first} {overview} {overview}"
    resume.projects = [{"name": "Example project", "highlights": [second, project],
                        "highlight_ids": ["EX01", "EX02"]},
                       {"name": "Example archive", "description": first}]
    resume.achievements = [project]

    final_check.check_resume(resume, with_bank(), SDET_JOB)

    assert [b.text for b in resume.experience[0].bullets] == [first]
    assert [b.text for b in resume.experience[1].bullets] == [distinct]
    assert resume.summary == overview
    assert resume.projects[0]["highlight_ids"] == ["EX02"]
    assert not resume.projects[1]["description"]
    assert not resume.achievements
    assert list(printed_bullets(resume)).count(first) == 1
    assert same_accomplishment(first, second) and not same_accomplishment(first, distinct)


@pytest.mark.parametrize("line, repeat", [
    ("Earned Northbank’s Beacon Award in Q1 2024 and Circle of Excellence Award for FY2024.", True),
    ("Received the Beacon Award.", True),
    ("Beacon Award, Q1 2024.", True),
    ("Earned the Beacon Award and the Innovation Star Award.", False),
    ("Earned stakeholder trust by improving engineering excellence across releases.", False),
    ("Tested the Beacon Award nomination portal with Playwright, covering voting, permissions and exports.", False),
])
def test_an_award_in_the_recognition_line_is_not_also_a_point(line, repeat):
    from types import SimpleNamespace
    from app.resume_duplicates import repeats_recognition

    role = SimpleNamespace(company="Northbank", recognition="Northbank Beacon Award, Q1 2024; Circle of Excellence Award, FY2024.")
    assert repeats_recognition(line, [role]) is repeat
    assert not repeats_recognition(line, [SimpleNamespace(company="Northbank", recognition=None)])


def test_recognition_awards_are_neither_selected_nor_printed_as_points():
    from app import final_check, selection
    from app.errors import ConflictError
    from app.resume_duplicates import ensure_distinct
    from app.tailoring import Bullet

    award = "Earned the Beacon Award in Q1 2024 for engineering excellence."
    profile = with_bank()
    role = profile.experience[0]
    role.recognition = "Beacon Award, Q1 2024."
    record = next(r for r in profile.experience_bank if r.owner == role.company)
    profile.experience_bank.append(record.model_copy(update={"id": "AW01", "text": award}))
    job = SDET_JOB.model_copy(update={"description": SDET_JOB.description + "\nRequired: engineering excellence."})
    for confirmed in ((), ("AW01",)):
        chosen = selection.plan(profile, job, confirmed)
        assert "AW01" not in [rid for ids in chosen.selected.values() for rid in ids]

    resume, _ = _resume(FakeCloud())
    resume.experience[0].recognition = role.recognition
    resume.experience[0].bullets.append(Bullet(text=award, original=award, changed=False))
    with pytest.raises(ConflictError, match="Recognition"):
        ensure_distinct(resume)
    final_check.check_resume(resume, profile, job)
    assert award not in [b.text for b in resume.experience[0].bullets]
    ensure_distinct(resume)


def test_the_same_work_reworded_is_printed_once_per_employer():
    from app import final_check
    from app.resume_duplicates import repeats_point
    from app.tailoring import Bullet

    first = ("Investigated failed nightly runs for the billing platform, correlating API responses, application logs, "
             "and pod events to separate product defects from environment problems.")
    reworded = ("Supported incident management for billing services by investigating nightly failures through API "
                "responses, application logs, and pod events to separate product defects from environment issues.")
    distinct = "Automated mobile regression checks with Appium and Java and maintained UFT coverage."
    other = "Automated repeatable web regression checks using Selenium WebDriver, Java, and TestNG."
    assert repeats_point(first, reworded) and not repeats_point(distinct, other)

    resume, _ = _resume(FakeCloud())
    resume.experience[0].bullets = [Bullet(text=t, original=t, changed=False) for t in (first, reworded, distinct, other)]
    final_check.check_resume(resume, with_bank(), SDET_JOB)
    assert {b.text for b in resume.experience[0].bullets} == {first, distinct, other}


def test_the_summary_does_not_retell_a_bullet():
    from app import final_check
    from app.tailoring import Bullet

    bullet = "Led risk-based test planning across integration, business acceptance, performance, operability, and deployment-verification activities."
    retold = "Planned tests by risk across integration, business acceptance, performance, operability, and deployment verification."
    overview = "Quality engineer with experience in distributed services and release validation."
    resume, _ = _resume(FakeCloud())
    resume.experience[0].bullets = [Bullet(text=bullet, original=bullet, changed=False)]
    resume.summary = f"{overview} {retold}"
    assert any("retells" in p for p in summary_writer.sentence_problems(retold, [bullet], with_bank(), SDET_JOB, [bullet]))
    final_check.check_resume(resume, with_bank(), SDET_JOB)
    assert resume.summary == overview


def _summary_calls(llm):
    return [c for c in llm.calls if c["system"] == summary_writer.SYSTEM]


def test_the_summary_is_written_after_the_bullets_and_sees_the_page_and_the_whole_career():
    llm = FakeCloud(bullets={"CH01": ("R1", "Developed reusable Java API automation for microservices with REST Assured and "
                                            "JUnit 5 (fictional).")})
    resume, review = _resume(llm)
    call, = _summary_calls(llm)
    assert resume.summary == " ".join(s["text"] for s in GOOD_SUMMARY)            # whole paragraph, as written
    page, other = call["user"].split("VERIFIED RECORDS NOT ON THE PAGE")
    assert "[CH01] Contoso Health: Developed reusable Java API automation" in page.split("ALREADY ON THE PAGE")[1]
    assert all(e.company in page and e.title in page for e in with_bank().experience)
    assert re.search(r"\[no ID\] [^\n]*184 seconds", call["user"])                  # a measurement with conditions: not citable
    assert "SUMMARY" not in llm.calls[0]["user"] and "summary" not in resume_writer._Answer.model_json_schema()["properties"]
    assert review["writing"]["summary_records"] == [s["record_ids"] for s in GOOD_SUMMARY]


def test_a_failing_summary_sentence_goes_back_with_the_reason_and_the_paragraph_is_rewritten():
    bad = [{"text": "Developed reusable Java API automation for microservices using REST Assured and JUnit 5 (fictional).",
            "record_ids": ["CH01"]},
           {"text": "Cut release testing time by 70% for product teams (fictional).", "record_ids": ["CH02"]},
           {"text": "Has a strong background in various kinds of testing work (fictional).", "record_ids": ["CH02"]},
           {"text": "Knows the retail and payments systems this team builds and tests (fictional).", "record_ids": ["CH02"]}]
    llm = FakeCloud(summary=[GOOD_SUMMARY + bad, GOOD_SUMMARY])
    resume, review = _resume(llm)
    first, second = _summary_calls(llm)
    for reason in ("retells a bullet", "70", "vague", "no record shows retail, payments"):
        assert reason in second["user"] and reason not in first["user"]
    assert resume.summary == " ".join(s["text"] for s in GOOD_SUMMARY)
    assert {b["text"] for b in bad} <= {c["line"] for c in review["writing"]["checks"]}


def test_a_summary_that_never_holds_up_falls_back_to_your_lines_and_says_so():
    llm = FakeCloud(summary=[{"text": "Expert in everything with 30 years at 12 companies.", "record_ids": ["CH01"]}])
    resume, review = _resume(llm)
    assert len(_summary_calls(llm)) == summary_writer.ATTEMPTS
    assert resume.summary_source == "profile_evidence" and "30 years" not in resume.summary
    assert any("Professional Summary" in w for w in review["warnings"])


def test_career_wording_is_not_mistaken_for_a_result_a_number_or_a_new_claim():
    profile = with_bank()
    support = [r.text for r in profile.experience_bank]
    check = lambda text: summary_writer.sentence_problems(text, support, profile, SDET_JOB, [])
    assert check("API testing grew from data checks into Java automation used daily toward each release (fictional).") == []
    assert not any("metric" in p for p in check("Performance questions are answered with k6 experiments rather than opinions."))
    assert check("Moved from data checks at one employer to automation for services at another (fictional).") == []
    assert check("Finds the cause of failures, which suits a payments team with customers to protect (fictional).") == []
    assert any("domain" in p for p in check("Finds the cause of failures in payments systems (fictional)."))
    assert any("metric" in p for p in check("Performance questions were answered for 45 product teams with experiments."))
