from datetime import date, timedelta

import pytest

from app import job_search


@pytest.mark.parametrize("from_bank", [False, True])
def test_related_draft_stays_unverified_until_the_user_confirms_it(client, profile_data, make_job, fake_llm, from_bank):
    owner = profile_data["experience"][0]["company"]
    source = "Validated Kubernetes workload readiness and investigated application logs during deployment checks."
    profile_data["experience_bank"] = [{"id": "EX01", "owner": owner, "owner_kind": "experience",
                                      "status": "verified", "text": source}]
    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job(title="Cloud Engineer", description="Required skills:\n- Serverless",
                   required_skills=["Serverless"], preferred_skills=[])
    gap = client.get("/experience-gaps", params={"job_id": job["id"]}).raise_for_status().json()[0]
    url = f"/experience-gaps/{gap['id']}"
    proposal = ("If confirmed: Validated Kubernetes workload readiness during deployment checks and cross-checked "
                "application logs from the serverless processing path.")
    fake_llm.answer = {"text": source, "review_bullet": proposal}
    draft = client.post(f"{url}/draft").raise_for_status().json()
    record = client.post(f"{url}/bank-review").raise_for_status().json()
    assert record["id"] == draft["record_id"] and record["status"] == "unverified"
    assert record["owner"] == owner and record["text"] == proposal
    revised = ("If confirmed: Investigated application logs from the serverless processing path alongside "
               "Kubernetes workload readiness checks during deployment.")
    fake_llm.queue = [
        {"text": source, "review_bullet": "If confirmed: Used serverless tools to investigate application logs "
                                         "during routine Kubernetes workload readiness and deployment checks."},
        {"text": source, "review_bullet": revised},
    ]
    rewrite = client.post(f"{url}/draft", params={"again": True, "owner": owner}).raise_for_status().json()
    assert "Lead with the contribution" in fake_llm.calls[-1]["user"]
    assert rewrite["record_id"] == record["id"] and rewrite["review_text"] == revised
    assert client.post(f"{url}/bank-review").raise_for_status().json()["text"] == revised
    bank = client.get("/profile").json()["experience_bank"]
    assert [(r["id"], r["text"]) for r in bank] == [("EX01", source), (record["id"], revised)]
    assert client.get(f"/jobs/{job['id']}/requirements").json()["rows"][0]["strength"] == "transferable"
    text = revised.removeprefix("If confirmed: ")
    if from_bank:
        status_path = f"/profile/bank/{record['id']}"
        stale = client.patch(status_path, json={"status": "verified", "expected_text": proposal})
        assert stale.status_code == 409
        saved = client.patch(status_path, json={"status": "verified", "expected_text": revised}).raise_for_status().json()
        assert saved["id"] == record["id"] and saved["text"] == text
    else:
        confirm = {"owner": owner, "text": revised, "confirmed": True}
        assert client.post(f"{url}/confirm", json=confirm).status_code == 409
        saved = client.post(f"{url}/confirm", json={**confirm, "text": text}).raise_for_status().json()
        assert saved["record_id"] == record["id"]
    bank = client.get("/profile").json()["experience_bank"]
    verified = next(r for r in bank if r["id"] == record["id"])
    assert verified["status"] == "verified" and verified["text"] == text
    assert client.get(f"/jobs/{job['id']}/requirements").json()["rows"][0]["strength"] == "direct"


def test_technical_gap_review_creates_an_append_only_resume(client, profile_data, make_job, fake_llm):
    import json

    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job(title="SDET", description="Required qualifications:\n- Hands-on experience with Cypress\n"
                   "- Excellent communication skills\n- A bachelor's degree",
                   required_skills=["Cypress", "Communication"], preferred_skills=[])
    pending = client.get("/experience-gaps", params={"job_id": job["id"]}).json()
    assert [item["skill"].lower() for item in pending] == ["cypress"]
    gap = pending[0]
    assert job["pending_technical_gaps"] == 1
    assert all("cypress" not in rec["text"].lower() for rec in client.get("/profile").json()["experience_bank"])
    assert fake_llm.calls == []

    app = client.post("/applications", json={"job_id": job["id"]}).json()
    base = client.post(f"/applications/{app['id']}/drafts", json={"kind": "resume"})
    base.raise_for_status()
    owner = profile_data["experience"][0]["company"]
    url = f"/experience-gaps/{gap['id']}/confirm"
    assert client.post(url, json={"owner": owner, "text": gap["example"], "confirmed": True}).status_code == 409
    assert client.post(url, json={"owner": owner, "text": "Built Selenium tests for checkout.", "confirmed": True}
                       ).status_code == 409
    body = {"owner": owner, "text": "Built Cypress regression tests for checkout and verified error responses.",
            "confirmed": True}
    approved = client.post(url, json=body)
    approved.raise_for_status()
    client.app.state.preparer.wait()
    docs = client.get(f"/applications/{app['id']}/documents").json()
    resumes = [d for d in docs if d["kind"] == "resume"]
    assert [d["version"] for d in resumes] == [2, 1]
    assert resumes[1]["id"] == base.json()["id"]
    record_id = approved.json()["record_id"]
    role = next(r for r in json.loads(resumes[0]["content"])["experience"] if r["company"] == owner)
    assert any(b["source_id"] == record_id and b["text"] == body["text"] for b in role["bullets"])
    assert [r for r in client.get("/profile").json()["experience_bank"] if r["id"] == record_id
            ][0]["status"] == "verified"
    assert client.post(url, json=body).json()["record_id"] == approved.json()["record_id"]
    client.app.state.preparer.wait()
    assert len(client.get(f"/applications/{app['id']}/documents").json()) == len(docs)


def test_review_proposal_does_not_invent_how_an_ai_model_was_hosted(client, profile_data, make_job, fake_llm):
    owner = profile_data["experience"][0]["company"]
    source = "Compared Claude responses through AWS Bedrock while reviewing unfamiliar code paths and missing regression cases."
    profile_data["experience_bank"] = [{"id": "EX01", "owner": owner, "owner_kind": "experience",
                                      "status": "verified", "text": source}]
    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job(title="AI Engineer", description="Required skills:\n- Gemini",
                   required_skills=["Gemini"], preferred_skills=[])
    gap = client.get("/experience-gaps", params={"job_id": job["id"]}).raise_for_status().json()[0]
    good = ("If confirmed: Reviewed unfamiliar code paths and missing regression cases by comparing "
            "Gemini responses with Claude responses from AWS Bedrock.")
    fake_llm.queue = [
        {"text": source, "review_bullet": "If confirmed: Compared Gemini through AWS Bedrock while "
                                         "reviewing unfamiliar code paths and missing regression cases with Claude."},
        {"text": source, "review_bullet": good},
    ]
    saved = client.post(f"/experience-gaps/{gap['id']}/draft").raise_for_status().json()
    assert "runs through another named platform" in fake_llm.calls[-1]["user"]
    assert saved["review_text"] == good


def test_submitted_versions_and_scoped_edits_survive_new_drafts(client, profile_data, make_job):
    profile_data["experience_bank"] = [{"id": "EX01", "owner": profile_data["experience"][0]["company"],
        "owner_kind": "experience", "status": "verified", "text": "Built Playwright tests for the checkout API."}]
    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job(required_skills=["Playwright"])
    app_id = client.post("/applications", json={"job_id": job["id"], "status": "submission_attempted"}).json()["id"]
    original = client.post(f"/applications/{app_id}/drafts", json={"kind": "resume"}).json()
    candidate = {"section": "summary", "text": "Quality engineer with experience in API and browser testing."}
    check = client.post(f"/documents/{original['id']}/section", json=candidate)
    assert check.status_code == 200, check.text
    assert check.json()["document"] is None
    updated = client.post(f"/documents/{original['id']}/section", json={**candidate, "save": True}).json()["document"]
    assert updated["version"] == 2
    confirm = client.patch(f"/applications/{app_id}", json={"status": "submitted_confirmed",
        "submission_confirmation": "Example confirmation", "submitted_resume_id": original["id"],
        "next_action": "Review interview questions", "due_date": str(date.today()),
        "interview_at": "2026-11-30T15:00:00Z"})
    assert confirm.status_code == 200, confirm.text
    assert client.get(f"/applications/{app_id}").json()["next_action"] == "Review interview questions"
    prep = client.get(f"/applications/{app_id}/interview-prep").json()
    assert prep["versions"]["resume"] == {"id": original["id"], "version": 1, "submitted": True}
    assert client.patch(f"/applications/{app_id}", json={"due_date": None}).json()["due_date"] is None
    assert client.get(f"/applications/{app_id}").json()["submitted_resume_id"] == original["id"]


def test_saved_search_tracks_new_jobs_from_successful_runs(client, monkeypatch):
    urls = ["https://jobs.example.com/a"]

    def search(title, country, start, end, *args, **kwargs):
        return job_search.SearchResult(query=title, country=country, date_from=str(start), date_to=str(end),
            results=[job_search.FoundJob(source="fixture", title=title, company="Test", location="Toronto",
                                        url=url, posted=str(end)) for url in urls],
            sources=[job_search.SourceStatus(name="Fixture", ok=True)])

    monkeypatch.setattr(job_search, "search", search)
    today = date.today()
    result = client.post("/search/saved", json={"name": "SDET Canada", "filters": {
        "title": "SDET", "country": "CA", "date_from": str(today - timedelta(days=7)), "date_to": str(today)}})
    assert result.status_code == 201, result.text
    run = f"/search/saved/{result.json()['id']}/run"
    assert not client.post(run).json()["results"][0]["new_since_last_run"]
    urls.append("https://jobs.example.com/b")
    assert [row["new_since_last_run"] for row in client.post(run).json()["results"]] == [False, True]
    assert client.get("/search/latest").json()["result"]["results"][1]["new_since_last_run"]


def test_provider_benchmark_reuses_only_the_matching_saved_key(client, db_path, fake_llm, monkeypatch):
    from app import ai_settings, llm, metrics

    ai_settings.save(db_path, "claude", "fake-claude-benchmark-key", "fictional-claude")
    created = {}

    class MeasuredFake(type(fake_llm)):
        def generate_json(self, system, user, schema):
            metrics.note_usage(input_tokens=100, output_tokens=30)
            if "examples" in schema.get("properties", {}):
                return {"examples": []}
            return super().generate_json(system, user, schema)

    def factory(provider):
        def make(key, model):
            created[provider] = (key, model)
            fake = MeasuredFake()
            fake.model = model or f"fictional-{provider}"
            return fake
        return make

    monkeypatch.setattr(llm, "ClaudeClient", factory("claude"))
    monkeypatch.setattr(llm, "OpenAIClient", factory("openai"))
    case = client.get("/ai/benchmark/cases").json()[0]
    assert client.post("/ai/benchmark", json={"case_id": case["id"]}).status_code == 422
    response = client.post("/ai/benchmark", json={"case_id": case["id"],
        "openai_key": "fake-openai-benchmark-key", "rates": {"claude": {"input": 3, "output": 15}}})
    assert response.status_code == 200, response.text
    assert created["claude"] == ("fake-claude-benchmark-key", "fictional-claude")
    assert created["openai"][0] == "fake-openai-benchmark-key"
    results = {r["provider"]: r for r in response.json()["results"]}
    assert results["claude"]["estimated_usd"] > 0
    assert results["openai"]["estimated_usd"] is None
    assert all(r["summary"] and r["letter"] for r in results.values())
    assert "fake-openai-benchmark-key" not in response.text
    assert ai_settings.load(db_path)["provider"] == "claude"


def test_gaps_are_worked_out_for_a_job_saved_before_they_could_be(client, profile_data, make_job, db_path):
    import sqlite3
    # saved before gap review ran for it (here: before the profile existed, so there was nothing to compare)
    job = make_job(title="SDET", description="Required qualifications:\n- Hands-on experience with Cypress",
                   required_skills=["Cypress"], preferred_skills=[])
    assert job.get("pending_technical_gaps", 0) == 0
    client.put("/profile", json=profile_data).raise_for_status()
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM gap_suggestions").fetchone()[0] == 0
    # opening the job's application works them out once, so the banner and the review panel show
    assert client.get(f"/jobs/{job['id']}").json()["pending_technical_gaps"] == 1
    assert [g["skill"].lower() for g in client.get("/experience-gaps", params={"job_id": job["id"]}).json()] == ["cypress"]


def test_gap_prompts_keep_the_postings_spelling_and_say_what_would_count():
    from types import SimpleNamespace
    from app import gap_review
    job = SimpleNamespace(required_skills=["DevSecOps", "incident response"], preferred_skills=[],
                          description="Experience with DevSecOps and incident response.")
    assert gap_review._label("devsecops", job) == "DevSecOps"
    assert gap_review._label("incident response", job) == "Incident response"          # as a heading
    assert gap_review._label("incident response", job, heading=False) == "incident response"
    example = gap_review._example("incident response", "incident response")
    assert example.startswith("Draft only if true: Handled incident response for [system]")
    assert "complete a specific technical task" not in gap_review._example("scala", "Scala")


def test_combined_skills_are_checked_part_by_part():
    from app import gap_review
    assert gap_review._parts("Docker/GitHub Actions/Azure") == ["Docker", "GitHub Actions", "Azure"]
    assert gap_review._parts("version control (Git)") == ["Git"]
    assert gap_review._parts("CI/CD") == ["CI/CD"]


def test_a_skill_the_match_table_found_is_not_a_gap(client, profile_data, make_job):
    profile_data = {**profile_data, "skills": [*profile_data.get("skills", []), "JUnit"]}
    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job(title="SDET", description="Required qualifications:\n- Experience with TestNG/JUnit and Cypress",
                   required_skills=["TestNG/JUnit", "Cypress"], preferred_skills=[])
    skills = [g["skill"] for g in client.get("/experience-gaps", params={"job_id": job["id"]}).json()]
    assert "Cypress" in skills                                   # missing, spelled as the posting spells it
    assert not any("TestNG" in s or "JUnit" in s for s in skills)   # either one meets it, and JUnit is there


def test_the_ai_writes_the_gap_line_at_the_best_fitting_employer(client, profile_data, make_job, fake_llm):
    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job(title="SDET", description="Required qualifications:\n- Hands-on experience with Cypress",
                   required_skills=["Cypress"], preferred_skills=[])
    gap = client.get("/experience-gaps", params={"job_id": job["id"]}).json()[0]
    owner = profile_data["experience"][0]["company"]
    fake_llm.queue = [
        # first answer breaks the rules (a number, no skill named): it is sent back once with what to fix
        {"owner": owner, "text": "Built 40 browser tests for the checkout flow and checked validation errors.",
         "based_on": [], "why": "x"},
        {"owner": owner.upper(), "text": "Built Cypress tests for the checkout flow, checking form validation errors "
         "and payment confirmation pages before each release.", "based_on": [], "why": "Checkout testing happened there."},
    ]
    d = client.post(f"/experience-gaps/{gap['id']}/draft").json()
    assert d["draft_owner"] == owner and d["draft_text"].startswith("Built Cypress tests")
    assert "FIX:" in fake_llm.calls[1]["user"] and "numbers" in fake_llm.calls[1]["user"]
    assert owner in fake_llm.calls[0]["user"]                       # the employers and their records are given
    # kept: asking again without "again" makes no new AI call
    assert client.post(f"/experience-gaps/{gap['id']}/draft").json()["draft_text"] == d["draft_text"]
    assert len(fake_llm.calls) == 2
    bank = client.get("/profile").json()["experience_bank"]
    assert [(r["status"], r["text"]) for r in bank if "Cypress" in r["text"]] == [
        ("unverified", "If confirmed: " + d["draft_text"]),
    ]
    done = client.post(f"/experience-gaps/{gap['id']}/confirm",
                       json={"owner": d["draft_owner"], "text": d["draft_text"], "confirmed": True})
    assert done.status_code == 200, done.text
    assert any(r["text"] == d["draft_text"] for r in client.get("/profile").json()["experience_bank"])


@pytest.mark.parametrize("skill", ["Scikit-Learn", "PyTorch"])
def test_ml_gap_can_offer_and_use_a_related_bullet_without_claiming_the_tool(client, profile_data, make_job, fake_llm, skill):
    owner = profile_data["projects"][0]["name"]
    source = "Performed model evaluation on a labeled dataset to compare predictions with expected job classification labels."
    profile_data["experience_bank"] = [{"id": "EX01", "owner": owner, "owner_kind": "project",
                                      "text": source, "status": "verified"}]
    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job(title="ML Engineer", description=f"Required skills:\n- {skill}", required_skills=[skill], preferred_skills=[])
    gap, = client.get("/experience-gaps", params={"job_id": job["id"]}).raise_for_status().json()
    fake_llm.answer = {"text": source, "review_bullet": ""}
    url = f"/experience-gaps/{gap['id']}"
    drafted = client.post(f"{url}/draft", params={"again": True}).raise_for_status().json()
    assert len(fake_llm.calls) == 1
    assert drafted["draft_is_related"] and drafted["draft_text"] == source and drafted["draft_owner"] == owner
    body = {"owner": owner, "text": source, "confirmed": True, "related": True}
    stale = client.post(f"{url}/confirm", json={**body, "text": f"Trained a model using {skill} for job classification."})
    assert stale.status_code == 409
    saved = client.post(f"{url}/confirm", json=body).raise_for_status().json()
    client.app.state.preparer.wait()
    assert saved["record_id"] == "EX01"
    docs = client.get(f"/applications/{saved['application_id']}/documents").json()
    assert any(source in doc["content"] for doc in docs if doc["kind"] == "resume")
    assert client.get("/experience-gaps", params={"job_id": job["id"]}).json()[0]["id"] == gap["id"]
    assert client.post(f"{url}/confirm", json=body).raise_for_status().json()["record_id"] == "EX01"
    client.app.state.preparer.wait()
    assert len(client.get(f"/applications/{saved['application_id']}/documents").json()) == len(docs)


@pytest.mark.parametrize("blank", [False, True])
def test_an_unusable_ai_gap_draft_gets_a_finished_unverified_example(client, profile_data, make_job, fake_llm, blank):
    from app import bank

    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job(title="SDET", description="- Cypress", required_skills=["Cypress"], preferred_skills=[])
    gap, = client.get("/experience-gaps", params={"job_id": job["id"]}).json()
    owner = profile_data["experience"][0]["company"]
    fake_llm.answer = {} if blank else {
        "owner": owner, "text": "Tested Cypress on {workflow} to verify [result] and detect regressions before releases.",
        "based_on": [], "why": "",
    }
    url = f"/experience-gaps/{gap['id']}"
    draft = client.post(f"{url}/draft", params={"again": True, "owner": owner}).raise_for_status().json()
    assert len(fake_llm.calls) == 2 and "FIX:" in fake_llm.calls[-1]["user"]
    assert draft["draft_owner"] == owner and "Cypress" in draft["draft_text"]
    assert not bank.has_unfilled_details(draft["draft_text"])
    record = client.post(f"{url}/bank-review").raise_for_status().json()
    assert record["status"] == "unverified" and record["text"] == bank.REVIEW_PREFIX + draft["draft_text"]
    report = client.get(f"/jobs/{job['id']}/requirements").raise_for_status().json()
    assert report["rows"][0]["strength"] != "direct"


def test_testing_practices_are_matched_to_verified_work_and_clear_stale_gaps(client, profile_data, make_job):
    from app import technical_requirements

    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job(title="SDET", description="Required skills:\n- Performance testing\n- Automation frameworks",
                   required_skills=["performance testing", "automation frameworks"], preferred_skills=[])
    path = f"/jobs/{job['id']}/requirements"
    assert {r["strength"] for r in client.get(path).json()["rows"]} == {"gap"}
    owner = profile_data["experience"][0]["company"]
    profile_data["experience_bank"] = [
        {"id": "EX01", "text": "Designed k6 workloads for sustained API traffic, measuring latency and throughput.",
         "status": "verified", "owner": owner, "owner_kind": "experience"},
        {"id": "EX02", "text": "Developed reusable Java automation with Cucumber and JUnit for API regressions.",
         "status": "verified", "owner": owner, "owner_kind": "experience"},
    ]
    client.put("/profile", json=profile_data).raise_for_status()
    rows = client.get(path).raise_for_status().json()["rows"]
    assert len(rows) == 2
    assert {r["records"][0]["id"] for r in rows if r["strength"] == "direct"} == {"EX01", "EX02"}
    assert client.get("/experience-gaps", params={"job_id": job["id"]}).json() == []
    assert not technical_requirements.supports("Watched API latency in production.", ("performance testing",))
    assert not technical_requirements.supports("Ran tests with Selenium.", ("automation frameworks",))
    assert not technical_requirements.supports("Worked without running load tests.", ("performance testing",))


def test_several_confirmed_lines_are_added_together_and_the_resume_is_written_once(client, profile_data, make_job,
                                                                                   monkeypatch):
    from app import preparation
    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job(title="SDET", description="Required qualifications:\n- Cypress\n- Gatling",
                   required_skills=["Cypress", "Gatling"], preferred_skills=[])
    gaps = {g["skill"]: g for g in client.get("/experience-gaps", params={"job_id": job["id"]}).json()}
    assert set(gaps) == {"Cypress", "Gatling"}
    runs = []
    monkeypatch.setattr(preparation.Preparer, "refresh_resume", lambda self, aid: runs.append(aid) or None)
    owner = profile_data["experience"][0]["company"]
    lines = {"Cypress": "Built Cypress tests for the checkout flow and checked form validation errors.",
             "Gatling": "Ran Gatling load tests on the checkout API and compared response times between builds."}
    # one bad line: nothing is added
    bad = client.post("/experience-gaps/confirm", json={"confirmed": True, "items": [
        {"id": gaps["Cypress"]["id"], "owner": owner, "text": lines["Cypress"]},
        {"id": gaps["Gatling"]["id"], "owner": owner, "text": "Did some [thing] here."}]})
    assert bad.status_code == 409 and bad.json()["detail"].startswith("Gatling:")
    assert not any(r["id"].startswith("GAP") for r in client.get("/profile").json()["experience_bank"])
    ok = client.post("/experience-gaps/confirm", json={"confirmed": True, "items": [
        {"id": gaps[s]["id"], "owner": owner, "text": t} for s, t in lines.items()]})
    assert ok.status_code == 200, ok.text
    assert len(ok.json()["record_ids"]) == 2 and len(ok.json()["application_ids"]) == 1
    assert runs == ok.json()["application_ids"]                     # one resume run for both lines
    bank = client.get("/profile").json()["experience_bank"]
    assert {r["text"] for r in bank if r["id"].startswith("GAP")} == set(lines.values())
    assert client.get("/experience-gaps", params={"job_id": job["id"]}).json() == []


def test_a_bullet_suggestion_retries_work_already_in_the_resume(client, db_path, profile_data, make_job, fake_llm):
    from app import database, repository, tailoring

    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job(title="Quality Engineer", description="Required skills:\n- Cypress",
                   required_skills=["Cypress"], preferred_skills=[])
    aid = client.post("/applications", json={"job_id": job["id"]}).raise_for_status().json()["id"]
    initial = client.post(f"/applications/{aid}/drafts", json={"kind": "resume"}).raise_for_status().json()
    resume = tailoring.TailoredResume.model_validate_json(initial["content"])
    template = ("Checked browser checkout behavior with {tool}, verifying rejected payment details "
                "and recording which errors reached the customer.")
    original = template.format(tool="Selenium")
    resume.experience[0].bullets.append(tailoring.Bullet(text=original, original=original, changed=False))
    with database.connect(db_path) as conn:
        repository.add_document(conn, aid, "resume", "", resume.model_dump_json(), "agent", None, {})
    gap, = client.get("/experience-gaps", params={"job_id": job["id"]}).raise_for_status().json()
    owner = resume.experience[1].company
    distinct = ("Built Cypress regression tests for bookmark settings, verifying that saved preferences "
                "persisted after the user signed out and back in.")
    fake_llm.queue = [{"owner": owner, "text": template.format(tool="Cypress")},
                      {"owner": owner, "text": distinct}]
    drafted = client.post(f"/experience-gaps/{gap['id']}/draft").raise_for_status().json()
    assert drafted["draft_text"] == distinct
    assert "already on the résumé" in fake_llm.calls[-1]["user"]


def test_copying_a_bullet_to_another_employer_is_rejected_on_save(client, profile_data, make_job):
    from app import tailoring

    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job()
    aid = client.post("/applications", json={"job_id": job["id"]}).raise_for_status().json()["id"]
    doc = client.post(f"/applications/{aid}/drafts", json={"kind": "resume"}).raise_for_status().json()
    resume = tailoring.TailoredResume.model_validate_json(doc["content"])
    copied = resume.experience[0].bullets[0].text
    result = client.post(f"/documents/{doc['id']}/section",
                         json={"section": "bullet", "role_index": 1, "item_index": 0, "text": copied, "save": True})
    assert result.status_code == 409 and "repeated résumé point" in result.json()["detail"]
    assert len(client.get(f"/applications/{aid}/documents").raise_for_status().json()) == 1
