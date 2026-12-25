"""Exactly two full pages for everyone: a small experience bank never hides the points saved under each job, and a
résumé that would come out short uses more of them. FICTIONAL people."""

import json

from app import bank, selection, tailoring
from app.schemas import BankRecord, JobOut, Profile
from tests.test_bank import SDET_JOB
from tests.test_resume_writer import FakeCloud

POINTS = {
    "Northwind (fictional)": [
        "Built pytest checks for the billing interface that flag missing fields.",
        "Automated the booking screens in Selenium for a nightly run.",
        "Compared ledger exports with the warehouse in SQL at month end.",
        "Set up Jenkins jobs that run smoke suites on each merge.",
        "Packaged a claims sandbox in Docker for every tester.",
        "Wrote defect reports with logs and exact reproduction steps."],
    "Fabrikam (fictional)": [
        "Maintained Postman collections for partner onboarding.",
        "Ran k6 load scripts before the seasonal ticket sale.",
        "Reviewed signup forms for keyboard and screen reader use.",
        "Rehearsed the customer archive migration with two vendors.",
        "Kept Grafana alert rules for failed payment batches."],
}


def person(**extra) -> Profile:
    starts = iter(["2021-01", "2018-01"])
    return Profile.model_validate({
        "full_name": "Priya Example (FICTIONAL)", "skills": ["Python", "Selenium", "SQL", "Jenkins"],
        "summary": "QA engineer (fictional).",
        "experience": [{"company": c, "title": "QA Engineer", "start_date": next(starts), "highlights": h}
                       for c, h in POINTS.items()], **extra})


def confirmed(owner="Northwind (fictional)", text="Wrote Java contract tests with REST Assured for the partner gateway.", **kw):
    return BankRecord(**{"id": "GAP01", "text": text, "owner": owner, "owner_kind": "experience", "status": "verified",
                         "status_note": "Confirmed from technical gap review", "added_for_resume": True, **kw})


def printed(llm, profile, job=SDET_JOB):
    content, review = tailoring.tailor(llm, profile, job)
    resume = tailoring.TailoredResume(**json.loads(content))
    return [[b.text for b in role.bullets] for role in resume.experience], review


class Local(FakeCloud):
    writes_whole_resume = False

    def generate_json(self, system, user, schema, **kw):
        return {"bullets": [], "sentences": []}


def test_one_confirmed_gap_does_not_hide_the_rest_of_the_career():
    for llm in (FakeCloud(), Local()):
        (first, second), _ = printed(llm, person(experience_bank=[confirmed()]))
        assert len(first) == 7 and len(second) == 5, type(llm).__name__


def test_without_any_bank_every_role_keeps_its_points():
    for llm in (FakeCloud(), Local()):
        roles, _ = printed(llm, person())
        assert [len(r) for r in roles] == [6, 5], type(llm).__name__


def test_the_ai_is_asked_for_every_record_only_when_there_is_room():
    llm = FakeCloud()
    printed(llm, person())
    assert "for EVERY record above" in llm.calls[0]["user"]


def test_points_you_rejected_or_did_not_confirm_stay_off():
    rejected = POINTS["Fabrikam (fictional)"][1]
    p = person(experience_bank=[confirmed(), confirmed(id="AB01", owner="Fabrikam (fictional)", text=rejected,
                                                       status="not_true", status_note=None, added_for_resume=False)])
    assert rejected not in [r.text for r in bank.verified(bank.complete(p))]


def test_an_employer_with_a_full_set_of_records_keeps_to_them():
    p = person(resume_settings={"max_bullets": [2, 2]}, experience_bank=[
        confirmed(id=f"AB{i:02d}", text=text, status_note=None, added_for_resume=False)
        for i, text in enumerate(["Diagnosed failing cluster rollouts from pod events.", "Traced slow queries to a missing index."])])
    owners = [r.owner for r in bank.complete(p).experience_bank if r.id.startswith("CV")]
    assert set(owners) == {"Fabrikam (fictional)"}
    assert bank.complete(bank.complete(p)) == bank.complete(p)


def test_two_roles_at_one_employer_each_keep_their_own_points():
    p = person(experience_bank=[confirmed()])
    p = p.model_copy(update={"experience": [e.model_copy(update={"company": "Northwind (fictional)"}) for e in p.experience]})
    (first, second), _ = printed(FakeCloud(), p)
    assert not set(first) & set(second)
    assert set(second) <= set(POINTS["Fabrikam (fictional)"]) and len(second) == 5


def test_a_long_entry_is_several_points_but_a_leaning_sentence_stays():
    assert bank.saved_points(["Built the nightly suite for the billing service. Trained four analysts to read its test reports."]) == [
        "Built the nightly suite for the billing service.", "Trained four analysts to read its test reports."]
    leaning = "Built the nightly suite for the billing service. This cut the manual checks before release."
    assert bank.saved_points([leaning]) == [leaning]


def test_nothing_is_added_when_the_pages_are_already_full():
    p = bank.complete(person(experience_bank=[confirmed()]))
    plan = selection.plan(p, SDET_JOB)
    fuller, missing = selection.fill_out(p.model_copy(update={"resume_settings": p.resume_settings.model_copy(
        update={"min_bullets": [0]})}), SDET_JOB, plan, 0.0)
    assert fuller.selected == plan.selected and missing == 0


def test_a_short_resume_lists_every_skill_and_its_own_summary():
    p = person(summary="QA engineer (fictional). Knows where booking and payment systems disagree and why (fictional).",
               skills=["Python", "Selenium", "SQL", "Jenkins", "Confluence", "Zephyr"])
    content, _ = tailoring.tailor(Local(), p, SDET_JOB)
    resume = tailoring.TailoredResume(**json.loads(content))
    listed = {s for g in resume.skill_groups for s in g["skills"]} or set(resume.skills)
    assert {"Python", "SQL", "Jenkins", "Confluence", "Zephyr"} <= listed
    assert "booking and payment systems disagree" in resume.summary


def test_a_summary_line_that_repeated_a_bullet_makes_way_for_your_own(monkeypatch):
    repeated = POINTS["Northwind (fictional)"][0]
    monkeypatch.setattr(tailoring, "compose_summary", lambda *a, **k: (f"QA engineer (fictional). {repeated}", []))
    monkeypatch.setattr(tailoring, "EXACT_LINES", False)
    p = person(summary="QA engineer (fictional). Knows where booking and payment systems disagree and why (fictional).")
    content, _ = tailoring.tailor(Local(), p, SDET_JOB)
    summary = json.loads(content)["summary"]
    assert repeated not in summary and "booking and payment systems disagree" in summary
