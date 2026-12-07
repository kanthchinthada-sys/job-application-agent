import json
from contextlib import closing

from app import database, gap_review, repository, resume_pdf_review


def _draft(client, db_path, profile, make_job, job=None):
    if job is None:
        job = make_job(title="Test Engineer", required_skills=["Kubernetes integration testing", "Cypress", "Go", "Communication"],
                       preferred_skills=["PostgreSQL", "Postgres", "Kubernetes integration testing", "AWS"])
    application_id = client.post("/applications", json={"job_id": job["id"]}).json()["id"]
    role = profile["experience"][0]
    content = {"name": profile["full_name"], "headline": None, "contact": {},
               "summary": "Built Kubernetes tooling. Improved integration testing for checkout.", "summary_source": "profile",
               "skills": ["Postgres"], "experience": [{"company": role["company"], "title": role["title"],
               "location": role.get("location"), "start_date": role["start_date"], "end_date": role.get("end_date"),
               "bullets": [{"text": "Helped the team go through regression results.", "original": "Reviewed results.",
                            "changed": True}], "omitted": 0}],
               "projects": [{"name": "Fictional Tools", "description": "Built a local service.", "skills": []}],
               "education": [], "certifications": [], "achievements": []}
    with closing(database.connect(db_path)) as conn:
        return repository.add_document(conn, application_id, "resume", "", json.dumps(content), "ai", None, {})


def test_verified_match_preview_revalidates_approval_and_keeps_versions(client, db_path, profile_data, make_job, fake_llm):
    employer = profile_data["experience"][0]["company"]
    profile_data["experience_bank"] = [
        {"id": "EX01", "owner": employer, "owner_kind": "experience", "status": "verified",
         "text": "Built Kubernetes integration testing fixtures in Go to verify test namespace cleanup."},
        {"id": "EX02", "owner": employer, "owner_kind": "experience", "status": "unverified",
         "text": "Implemented Cypress regression tests on checkout."},
        {"id": "EX03", "owner": employer, "owner_kind": "experience", "status": "verified",
         "text": "Reviewed an AWS deployment design.", "caveat": "Design review only, without AWS access."},
    ]
    client.put("/profile", json=profile_data).raise_for_status()
    doc = _draft(client, db_path, profile_data, make_job)
    base = f"/documents/{doc.id}"
    report = client.get(f"{base}/technical-coverage").raise_for_status().json()
    assert report["score"] == 12.5
    assert report["required"] == {"total": 3, "covered": 0, "demonstrated": 0}
    assert report["preferred"] == {"total": 2, "covered": 1, "demonstrated": 0}
    assert [r["placement"] for r in report["rows"]] == ["verified", "gap", "verified", "skills", "verified"]
    evidence = f"{base}/verified-evidence"
    assert client.post(evidence, json={"keyword": "Cypress", "record_id": "EX02"}).status_code == 409
    assert client.post(evidence, json={"keyword": "AWS", "record_id": "EX03"}).status_code == 409
    request = {"keyword": "Kubernetes integration testing", "record_id": "EX01"}
    preview = client.post(evidence, json=request).raise_for_status().json()
    assert preview["document"] is None and preview["replaces"] is None
    assert preview["after"]["score"] == 62.5
    assert preview["after"]["required"]["demonstrated"] == 2
    assert client.post(evidence, json={**request, "approval": "1" * 64}).status_code == 409
    assert len(client.get(f"/applications/{doc.application_id}/documents").json()) == 1
    payload = {**request, "approval": preview["approval"]}
    saved = client.post(evidence, json=payload).raise_for_status().json()["document"]
    assert saved["version"] == 2
    assert saved["review"]["facts_used"] == ["EX01"]
    previous = json.loads(doc.content)["experience"][0]["bullets"]
    bullets = json.loads(saved["content"])["experience"][0]["bullets"]
    assert [b["text"] for b in bullets] == [b["text"] for b in previous] + [preview["text"]]
    with closing(database.connect(db_path)) as conn:
        job_id = repository.get_application(conn, doc.application_id).job_id
        assert gap_review.approved_record_ids(conn, job_id) == ("EX01",)
    assert client.post(evidence, json=payload).raise_for_status().json()["document"]["id"] == saved["id"]
    assert len(client.get(f"/applications/{doc.application_id}/documents").json()) == 2
    assert not fake_llm.calls


def test_one_batch_adds_old_verified_evidence_and_new_confirmed_evidence(client, db_path, profile_data, make_job):
    owner = profile_data["experience"][0]["company"]
    profile_data["experience_bank"] = [{"id": "EX01", "owner": owner, "owner_kind": "experience",
        "status": "verified", "text": "Implemented Cypress regression tests for checkout and checked form validation."}]
    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job(title="SDET", description="Required skills:\n- Cypress\n- Gatling",
                   required_skills=["Cypress", "Gatling"], preferred_skills=[])
    old = _draft(client, db_path, profile_data, make_job, job)
    params = {"job_id": job["id"]}
    verified = client.get("/experience-gaps/verified", params=params).raise_for_status().json()
    assert [(r["keyword"], r["options"][0]["record_id"]) for r in verified] == [("Cypress", "EX01")]
    gap = client.get("/experience-gaps", params=params).raise_for_status().json()[0]
    base = {**params, "verified_ids": ["EX01"], "confirmed": True, "report_errors": True}
    payload = {**base, "items": [{"id": gap["id"], "owner": owner,
                                 "text": "If confirmed: Ran Gatling load checks before the release."}]}
    rejected = client.post("/experience-gaps/confirm", json=payload).raise_for_status().json()
    assert not rejected["record_ids"] and not rejected["application_ids"] and rejected["rejected"]
    payload["items"][0]["text"] = "Ran Gatling load checks on the payments API during release validation."
    accepted = client.post("/experience-gaps/confirm", json=payload).raise_for_status().json()
    assert accepted["application_ids"] == [old.application_id] and len(accepted["record_ids"]) == 2
    client.app.state.preparer.wait()
    versions = client.get(f"/applications/{old.application_id}/documents").raise_for_status().json()
    assert [doc["version"] for doc in versions] == [2, 1]
    coverage = client.get(f"/documents/{versions[0]['id']}/technical-coverage").raise_for_status().json()
    assert coverage["score"] == 100 and all(row["placement"] == "bullet" for row in coverage["rows"])
    bullets = json.loads(versions[0]["content"])["experience"][0]["bullets"]
    assert not set(accepted["record_ids"]).intersection(bullets[0]["source_ids"] + [bullets[0]["source_id"]])
    assert set(accepted["record_ids"]) <= {bullet["source_id"] for bullet in bullets[1:]}


def test_pdf_check_reports_keyword_and_reading_order_loss(client, db_path, profile_data, make_job, monkeypatch):
    from app import resume_match, resume_render, tailoring
    from app.schemas import JobOut, Profile

    client.put("/profile", json=profile_data).raise_for_status()
    doc = _draft(client, db_path, profile_data, make_job)
    resume = tailoring.TailoredResume.model_validate_json(doc.content)
    resume.summary = "Used Go and Cypress to test Kubernetes integration testing infrastructure."
    app = client.get(f"/applications/{doc.application_id}").json()
    job = JobOut.model_validate(client.get(f"/jobs/{app['job_id']}").json())
    coverage = resume_match.analyze(resume, Profile.model_validate(profile_data), job)
    role = resume.experience[0]
    dates = f"{resume_render._month(role.start_date)} - {resume_render._month(role.end_date)}"
    employer = role.company + (f" | {role.location}" if role.location else "")
    extracted = (f"CORE SKILLS\nPostgres\nPROFESSIONAL SUMMARY\nGo and Kubernetes integration\n testing\n"
                 f"PROFESSIONAL EXPERIENCE\n{employer}\n{dates}\n{role.title}\nPROJECTS\nFictional Tools")
    monkeypatch.setattr(resume_pdf_review.resume_import, "extract_text", lambda name, data: extracted)
    result = resume_pdf_review.check(b"%PDF fixture", resume, coverage)
    assert result.readable
    assert result.required_found == ["Kubernetes integration testing", "Go"]
    assert result.required_missing == ["Cypress"]
    assert result.issues == ["Section headings came out in a different reading order."]


def test_uncovered_40_percent_uses_posting_skills_and_queues_the_same_gap(client, db_path, profile_data, make_job):
    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job(title="SDET", description="About us:\nOur company uses AWS.\n\n"
                   "Required Qualifications:\n- Kubernetes\n- Cypress\n- Excellent communication.\n\n"
                   "Nice to have:\n- PostgreSQL\n\nBenefits:\nAccess to Docker training.",
                   required_skills=["Working with Customer Success stakeholders", "AWS"], preferred_skills=[])
    doc = _draft(client, db_path, profile_data, make_job, job)
    report = client.get(f"/documents/{doc.id}/technical-coverage").raise_for_status().json()
    assert report["score"] == 60
    assert {r["keyword"] for r in report["rows"]} == {"Kubernetes", "Cypress", "PostgreSQL"}
    missing = [r for r in report["rows"] if r["placement"] not in {"bullet", "skills", "mention"}]
    assert [r["keyword"] for r in missing] == ["Cypress"]
    gaps = client.get("/experience-gaps", params={"job_id": job["id"]}).raise_for_status().json()
    assert [(x["skill"], x["requirement"]) for x in gaps] == [("Cypress", "Cypress")]
    job_match = client.get(f"/jobs/{job['id']}/requirements").raise_for_status().json()
    assert {r["requirement"] for r in job_match["rows"]} == {r["keyword"] for r in report["rows"]}
    client.put("/profile", json={**profile_data, "skills": [*profile_data["skills"], "Cypress"]}).raise_for_status()
    profile_only = client.get(f"/documents/{doc.id}/technical-coverage").raise_for_status().json()
    cypress = next(r for r in profile_only["rows"] if r["keyword"] == "Cypress")
    assert cypress["placement"] == "profile" and cypress["needs_bank_evidence"] and profile_only["score"] == 60
    assert [x["skill"] for x in client.get("/experience-gaps", params={"job_id": job["id"]}).json()] == ["Cypress"]


def test_tools_listed_as_examples_are_one_requirement(client, profile_data, make_job):
    client.put("/profile", json={**profile_data, "skills": ["Playwright"]}).raise_for_status()
    job = make_job(title="SDET", description="Required skills:\n- Experience with browser tools such as Cypress, "
                   "Playwright and Selenium.\n- Kotlin.", required_skills=["Cypress", "Playwright", "Selenium"])
    rows = client.get(f"/jobs/{job['id']}/requirements").raise_for_status().json()["rows"]
    assert [(row["requirement"], row["missing"]) for row in rows] == [
        ("Cypress or Playwright or Selenium", []), ("Kotlin", ["Kotlin"]),
    ]
    pending = client.get("/experience-gaps", params={"job_id": job["id"]}).raise_for_status().json()
    assert [row["skill"] for row in pending] == ["Kotlin"]


def test_activity_can_show_alerting_without_claiming_a_different_tool():
    from app import technical_requirements as requirements

    work = "Configured Prometheus alert rules for sustained API error rates and notified the owning team."
    assert requirements.supports(work, requirements.options("Alerting"))
    assert requirements.relates(work, requirements.options("Datadog"))
    assert not requirements.supports(work, requirements.options("Datadog"))
    assert not requirements.supports("Built Grafana dashboards for CPU usage.", requirements.options("Alerting"))
    assert not requirements.supports("Never configured Prometheus alert rules.", requirements.options("Alerting"))
    assert requirements.supports("Set up Datadog monitors for API latency.", requirements.options("Datadog"))


def test_named_platform_gaps_have_related_bullets_and_documented_generation_counts_as_rag(
        client, profile_data, make_job, fake_llm):
    from app import technical_requirements as requirements

    owner = profile_data["experience"][0]["company"]
    profile_data["experience_bank"] = [
        {"id": "EX01", "owner": owner, "owner_kind": "experience", "status": "verified",
         "text": "Implemented retrieval over verified records so generated answers could be traced to their sources."},
        {"id": "EX02", "owner": owner, "owner_kind": "experience", "status": "verified",
         "text": "Validated data reconciliation, source-to-target mapping, and REST APIs for reporting workflows."},
    ]
    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job(title="Forward Deployed Engineer", description="Required skills:\n- Salesforce\n- SAP\n- POWERBI\n- RAG",
                   required_skills=["Salesforce", "SAP", "POWERBI", "RAG"], preferred_skills=[])
    rows = client.get(f"/jobs/{job['id']}/requirements").raise_for_status().json()["rows"]
    assert {row["requirement"]: row["strength"] for row in rows} == {
        "Salesforce": "transferable", "SAP": "transferable", "POWERBI": "transferable", "RAG": "direct"}
    gaps = client.get("/experience-gaps", params={"job_id": job["id"]}).raise_for_status().json()
    assert {requirements.key(r["skill"]) for r in gaps} == {"salesforce", "sap", "power bi"}
    bullet = "Validated source-to-target mapping and reconciled reporting data to check integration behavior."
    fake_llm.answer = {"text": bullet}
    from app.resume_duplicates import same_accomplishment
    from itertools import combinations

    drafts = []
    for gap in gaps:
        path = f"/experience-gaps/{gap['id']}"
        draft = client.post(f"{path}/draft").raise_for_status().json()
        drafts.append(draft)
        assert draft["draft_owner"] == owner
        assert client.post(f"{path}/draft").raise_for_status().json()["draft_text"] == draft["draft_text"]

    related = [draft for draft in drafts if draft["draft_is_related"]]
    assert len(related) == 1 and related[0]["draft_text"] == bullet
    assert "remains unverified" in related[0]["draft_note"]
    assert all(draft["review_text"].startswith("If confirmed:") for draft in drafts)
    assert not any(same_accomplishment(a["draft_text"], b["draft_text"]) for a, b in combinations(drafts, 2))
    assert any("already on the résumé or another suggestion" in call["user"] for call in fake_llm.calls)
    assert not requirements.supports("Validated RAG-style retrieval of OpenSearch diagnostic logs.", ("rag",))


def test_cloud_ai_requirements_separate_transferable_work_from_vector_search():
    from app import technical_requirements as requirements

    assert requirements.supports("Built a pgvector-backed retrieval layer to select verified records.", ("vector search",))
    assert not requirements.supports("Generated embeddings for a dataset without a retrieval workflow.", ("vector search",))
    models = "Compared output quality across OpenAI and Claude-backed configurations."
    for term in ("gemini", "aws bedrock"):
        assert requirements.relates(models, (term,))
        assert not requirements.supports(models, (term,))
    workflow = "Built AI agents that call tools to complete automated support workflows."
    for term in ("google adk", "multi-agent systems"):
        assert requirements.relates(workflow, (term,))
        assert not requirements.supports(workflow, (term,))
    deployment = "Deployed containerized services with health checks and structured logging."
    assert requirements.relates(deployment, ("serverless",))
    assert not requirements.supports(deployment, ("serverless",))


def test_uncatalogued_gap_can_use_model_selected_work_from_a_resume(client, profile_data, make_job, fake_llm):
    owner = profile_data["experience"][0]["company"]
    source = "Validated Databricks transformation rules and reconciled reporting data against source records."
    profile_data["experience"][0]["highlights"] = [source]
    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job(title="Data Engineer", description="Required skills:\n- Snowflake", required_skills=["Snowflake"],
                   preferred_skills=[])
    gap = client.get("/experience-gaps", params={"job_id": job["id"]}).raise_for_status().json()[0]
    proposal = "If confirmed: Reconciled Snowflake reporting data against source records while validating Databricks transformation rules."
    answer = {"owner": owner, "text": source, "related": True, "why": "Related data validation work.",
              "review_bullet": proposal}
    fake_llm.queue = [{**answer, "based_on": ["PROFILE_99"]}, {**answer, "based_on": ["PROFILE_1"]}]
    draft = client.post(f"/experience-gaps/{gap['id']}/draft").raise_for_status().json()
    assert draft["draft_is_related"] and draft["draft_text"] == source
    assert draft["review_text"] == proposal
    assert "Cite numbered evidence" in fake_llm.calls[1]["user"]


def test_a_saved_bullet_closes_a_pending_gap_even_when_it_cannot_be_inserted(
        client, db_path, profile_data, make_job, fake_llm):
    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job(title="QA Engineer", description="Required skills:\n- Cypress",
                   required_skills=["Cypress"], preferred_skills=[])
    doc = _draft(client, db_path, profile_data, make_job, job)
    url = f"/experience-gaps?job_id={job['id']}"
    gap, = client.get(url).raise_for_status().json()
    profile_data["experience_bank"] = [{
        "id": "EX01", "owner": profile_data["experience"][0]["company"], "owner_kind": "experience",
        "status": "verified", "text": "Reviewed Cypress fixture design and suggested test data isolation.",
        "caveat": "Design review only.",
    }]
    client.put("/profile", json=profile_data).raise_for_status()

    draft = client.post(f"/experience-gaps/{gap['id']}/draft").raise_for_status().json()
    assert draft["already_covered"] and not fake_llm.calls
    assert client.get(url).raise_for_status().json() == []
    assert not client.get(f"/jobs/{job['id']}").raise_for_status().json().get("pending_technical_gaps")
    row, = client.get(f"/documents/{doc.id}/technical-coverage").raise_for_status().json()["rows"]
    assert row["placement"] == "verified" and not row["options"] and not row["needs_bank_evidence"]
    assert row["evidence"] == profile_data["experience_bank"][0]["text"]


def test_a_proposal_repeating_verified_work_is_replaced_before_it_can_be_confirmed(
        client, profile_data, make_job, fake_llm):
    from app.resume_duplicates import same_accomplishment

    owner = profile_data["experience"][0]["company"]
    template = ("Tested REST integrations with {tool}, comparing request behavior against browser failures "
                "and documenting discrepancies for investigation alongside developers.")
    profile_data["experience_bank"] = [{
        "id": "EX01", "owner": owner, "owner_kind": "experience",
        "status": "verified", "text": template.format(tool="Postman"),
    }]
    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job(title="QA Engineer", description="Required skills:\n- SoapUI",
                   required_skills=["SoapUI"], preferred_skills=[])
    gap, = client.get(f"/experience-gaps?job_id={job['id']}").raise_for_status().json()
    duplicate = template.format(tool="SoapUI")
    fake_llm.answer = {"owner": owner, "text": duplicate,
                       "review_bullet": "If confirmed: " + duplicate}
    url = f"/experience-gaps/{gap['id']}"
    draft = client.post(f"{url}/draft").raise_for_status().json()
    proposal = draft["review_text"].removeprefix("If confirmed: ")
    assert "SoapUI" in proposal and not same_accomplishment(proposal, duplicate)
    assert any("repeats a saved bullet" in call["user"] for call in fake_llm.calls)
    confirmed = client.post(f"{url}/confirm", json={"owner": draft["draft_owner"], "text": proposal, "confirmed": True})
    confirmed.raise_for_status()
    client.app.state.preparer.wait()
    assert client.get(f"/experience-gaps?job_id={job['id']}").raise_for_status().json() == []


def test_prototype_is_available_as_saved_evidence_for_the_first_resume(client, profile_data, make_job, fake_llm):
    owner = profile_data["experience"][1]["company"]
    text = "Built a reconciliation prototype that converted business mapping rules into executable validation checks."
    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job(title="Forward Deployed Engineer", description="Required skills:\n- Prototyping",
                   required_skills=["Prototyping"], preferred_skills=[])
    params = {"job_id": job["id"]}
    gap, = client.get("/experience-gaps", params=params).raise_for_status().json()
    profile_data["experience_bank"] = [{"id": "EX01", "owner": owner, "owner_kind": "experience",
                                        "status": "verified", "text": text}]
    client.put("/profile", json=profile_data).raise_for_status()

    assert client.post(f"/experience-gaps/{gap['id']}/draft").raise_for_status().json()["already_covered"]
    assert not fake_llm.calls
    assert client.get("/experience-gaps", params=params).raise_for_status().json() == []
    choices = client.get("/experience-gaps/verified", params=params).raise_for_status().json()
    assert choices[0]["options"][0]["record_id"] == "EX01"
    reply = client.post("/experience-gaps/confirm", json={**params, "verified_ids": ["EX01"], "items": [],
                                                        "confirmed": True}).raise_for_status().json()
    assert reply["record_ids"] == ["EX01"]
    client.app.state.preparer.wait()
    aid, = reply["application_ids"]
    documents = client.get(f"/applications/{aid}/documents").raise_for_status().json()
    content = next(d["content"] for d in documents if d["kind"] == "resume")
    assert text in content
    assert len(client.get("/profile").raise_for_status().json()["experience_bank"]) == 1


def test_repeated_fallback_offers_existing_related_bullet_without_copying_it(
        client, db_path, profile_data, make_job, fake_llm, monkeypatch):
    from app import tailoring

    owner = profile_data["experience"][0]["company"]
    template = ("Validated REST API integrations with {tool}, reconciling response fields against expected "
                "mappings and investigating rejected records during checkout.")
    verified = template.format(tool="Postman")
    profile_data["experience_bank"] = [{"id": "EX01", "owner": owner, "owner_kind": "experience",
                                        "status": "verified", "text": verified}]
    client.put("/profile", json=profile_data).raise_for_status()
    job = make_job(title="Integration Engineer", description="Required skills:\n- Salesforce",
                   required_skills=["Salesforce"], preferred_skills=[])
    doc = _draft(client, db_path, profile_data, make_job, job)
    resume = tailoring.TailoredResume.model_validate_json(doc.content)
    resume.experience[0].bullets.append(tailoring.Bullet(text=verified, original=verified, changed=False, source_id="EX01"))
    with closing(database.connect(db_path)) as conn:
        repository.add_document(conn, doc.application_id, "resume", "", resume.model_dump_json(), "ai", None, {})
    gap, = client.get("/experience-gaps", params={"job_id": job["id"]}).raise_for_status().json()
    monkeypatch.setattr(gap_review, "_fallback_examples", lambda skill: (template.format(tool=skill),))
    fake_llm.answer = {}
    url = f"/experience-gaps/{gap['id']}"
    suggestion = client.post(f"{url}/draft").raise_for_status().json()
    assert suggestion["draft_reused_id"] == "EX01" and suggestion["draft_text"] == verified
    confirmed = client.post(f"{url}/confirm", json={"owner": owner, "text": verified,
                                                   "confirmed": True, "related": True}).raise_for_status().json()
    assert confirmed["record_id"] == "EX01"
    client.app.state.preparer.wait()
    assert len(client.get("/profile").raise_for_status().json()["experience_bank"]) == 1
