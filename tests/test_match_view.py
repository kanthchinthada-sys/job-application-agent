"""The application's match card: backed tools go in by themselves, gaps get a suggestion, the score follows. FICTIONAL."""

import json

import pytest

SKILLS = ["Cypress", "Gatling", "Snowflake"]
CYPRESS = "Implemented Cypress regression tests for checkout and checked form validation."
SUGGESTION = ("Validated nightly order totals in Snowflake against the source ledger, tracing mismatched records back to "
              "the import step that dropped them.")


@pytest.fixture
def application(client, profile_data, make_job):
    owner = profile_data["experience"][0]["company"]
    profile_data["experience_bank"] = [
        {"id": "EX01", "owner": owner, "owner_kind": "experience", "status": "verified", "text": CYPRESS},
        {"id": "EX02", "owner": owner, "owner_kind": "experience", "status": "verified",
         "text": "Ran Gatling load checks on the payments API during release validation."}]
    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job(title="SDET", description="Required skills:\n- " + "\n- ".join(SKILLS),
                   required_skills=SKILLS, preferred_skills=[])
    return client.post("/applications", json={"job_id": job["id"]}).raise_for_status().json()["id"]


def _match(client, aid):
    return client.get(f"/applications/{aid}/match").raise_for_status().json()


def test_backed_tools_go_in_without_picking_them_and_the_score_follows_the_gaps(client, application, fake_llm, profile_data):
    base = f"/applications/{application}"
    first = _match(client, application)
    assert first["resume_version"] is None and first["score"] == 66.7
    assert {t["keyword"] for t in first["added"]} == {"Cypress", "Gatling"}
    gap, = first["gaps"]
    assert gap["keyword"] == "Snowflake" and not gap["dismissed"] and gap["text"] is None
    assert fake_llm.calls == [] and client.get(f"{base}/documents").json() == []       # nothing written yet

    fake_llm.answer = {"owner": profile_data["experience"][0]["company"], "text": SUGGESTION, "based_on": ["EX02"],
                       "why": "Release checks happened there."}
    url = f"/experience-gaps/{gap['suggestion_id']}"
    client.post(f"{url}/draft").raise_for_status()
    suggested, = _match(client, application)["gaps"]
    assert suggested["text"] == SUGGESTION and _match(client, application)["score"] == 66.7    # a suggestion is no evidence
    saved = client.post(f"{url}/confirm", json={"owner": suggested["owner"], "text": SUGGESTION, "confirmed": True,
                                               "generate": False}).raise_for_status().json()
    client.app.state.preparer.wait()
    assert saved["preparation"] is None and client.get(f"{base}/documents").json() == []   # you decide when to write it
    assert _match(client, application)["score"] == 100 and not _match(client, application)["gaps"]

    resume = client.post(f"{base}/drafts", json={"kind": "resume"}).raise_for_status().json()
    printed = {b["text"] for role in json.loads(resume["content"])["experience"] for b in role["bullets"]}
    assert {CYPRESS, SUGGESTION} <= printed
    after = _match(client, application)
    assert after["score"] == 100 and after["resume_version"] == 1 and not after["waiting"]


def test_a_point_added_after_the_resume_waits_for_the_next_version(client, application, fake_llm, profile_data):
    base = f"/applications/{application}"
    client.post(f"{base}/drafts", json={"kind": "resume"}).raise_for_status()
    before = _match(client, application)
    assert before["score"] == 66.7 and before["resume_version"] == 1
    client.post(f"/experience-gaps/{before['gaps'][0]['suggestion_id']}/confirm", json={
        "owner": profile_data["experience"][0]["company"], "text": SUGGESTION, "confirmed": True, "generate": False,
    }).raise_for_status()
    waiting = _match(client, application)
    assert waiting["score"] == 66.7 and waiting["after_update"] == 100       # the résumé itself has not changed
    assert [t["keyword"] for t in waiting["waiting"]] == ["Snowflake"]
    client.post(f"{base}/drafts", json={"kind": "resume"}).raise_for_status()
    done = _match(client, application)
    assert done["score"] == 100 and done["resume_version"] == 2 and not done["waiting"]


def test_a_rejected_gap_stays_visible_and_can_be_reopened(client, application):
    gap, = _match(client, application)["gaps"]
    client.delete(f"/experience-gaps/{gap['suggestion_id']}").raise_for_status()
    rejected, = _match(client, application)["gaps"]
    assert rejected["dismissed"] and _match(client, application)["score"] == 66.7
    client.post(f"/experience-gaps/{gap['suggestion_id']}/reopen").raise_for_status()
    assert not _match(client, application)["gaps"][0]["dismissed"]
    assert client.post(f"/experience-gaps/{gap['suggestion_id']}/reopen").status_code == 404


def test_any_alternative_closes_the_gap(client, application, make_job, profile_data):
    job = make_job(title="Platform QA", description="Required skills:\n- Experience with Datadog or Splunk",
                   required_skills=["Datadog", "Splunk"], preferred_skills=[])
    aid = client.post("/applications", json={"job_id": job["id"]}).raise_for_status().json()["id"]
    gaps = _match(client, aid)["gaps"]
    if len(gaps) != 1 or len(gaps[0]["option_ids"]) != 2:
        pytest.fail(f"one gap with two options expected: {gaps}")
    other = "Splunk" if gaps[0]["skill"] == "Datadog" else "Datadog"
    client.post(f"/experience-gaps/{gaps[0]['suggestion_id']}/confirm", json={
        "owner": profile_data["experience"][0]["company"], "confirmed": True, "generate": False,
        "text": f"Traced failed regression jobs in {other} and matched the errors with the service that raised them."}).raise_for_status()
    done = _match(client, aid)
    assert done["score"] == 100 and not done["gaps"]


def test_suggestions_survive_a_bad_first_answer_and_never_fall_back_to_canned_text(client, application, fake_llm, profile_data):
    gap, = _match(client, application)["gaps"]
    owner, url = profile_data["experience"][0]["company"], f"/experience-gaps/{gap['suggestion_id']}/draft"
    bad = {"owner": owner, "based_on": [], "why": "", "text": "Validated 40 Snowflake loads with Databricks for [system]."}
    fake_llm.answer = bad
    failed = client.post(url)
    assert failed.status_code == 502 and "Try again" in failed.json()["detail"] and len(fake_llm.calls) == 3
    fixes = fake_llm.calls[-1]["user"]
    assert "numbers" in fixes and "placeholders" in fixes and "Remove Databricks" in fixes
    short = "Validated nightly order totals in Snowflake against the ledger."                # usable, only a bit short
    fake_llm.queue = [bad, {**bad, "text": short}, bad]
    assert client.post(url).raise_for_status().json()["draft_text"] == short
    fake_llm.answer = {**bad, "text": SUGGESTION}
    assert client.post(url, params={"again": True}).raise_for_status().json()["draft_text"] == SUGGESTION
    assert short in fake_llm.calls[-1]["user"]                                    # asked for a different task
