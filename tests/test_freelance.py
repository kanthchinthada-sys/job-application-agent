"""The freelance résumé: the tailored résumé with nothing on it to contact you by, kept apart from the one employers get."""

import json
import time

import pytest

from app import freelance, resume_render, tailoring
from app.errors import ConflictError
from app.schemas import Profile
from tests.test_layout import big_resume

SECRETS = ["jordan.sample.fictional@example.com", "555 0100", "linkedin.com/in/jordan-fictional", "github.com/jordan-fictional",
           "12 Fictional Street"]


@pytest.fixture
def private_profile(profile_data):
    profile_data["contact"] = {"email": SECRETS[0], "phone": "+1 555 0100", "address": "12 Fictional Street, Exampleville",
                               "location": "Exampleville", "links": ["https://www.linkedin.com/in/jordan-fictional"]}
    profile_data["projects"] = [{"name": "Test helper (fictional)", "description": "A pytest helper.",
                                 "link": "https://github.com/jordan-fictional/helper"}]
    profile_data["experience"][0]["highlights"].append(
        "Published the pytest helpers (https://github.com/jordan-fictional/helpers) for three teams.")
    return profile_data


def _generate(client, app_id, *steps):
    assert client.post(f"/applications/{app_id}/prepare", json={"steps": list(steps)}).status_code == 202
    for _ in range(200):
        run = client.get(f"/applications/{app_id}/prepare").json()
        if run["state"] in ("done", "failed"):
            break
        time.sleep(0.05)
    assert run["state"] == "done", run
    return run


@pytest.fixture
def made(client, private_profile, make_job):
    assert client.put("/profile", json=private_profile).status_code == 200
    app_id = client.post("/applications", json={"job_id": make_job()["id"]}).json()["id"]
    run = _generate(client, app_id, "freelance_resume")
    assert run["message"] == "The freelance resume is ready."
    return app_id, client.get(f"/applications/{app_id}/documents").json()[0]


def test_the_freelance_resume_shows_no_contact_details_anywhere(client, made):
    app_id, doc = made
    assert (doc["kind"], doc["version"]) == ("freelance_resume", 1)
    page = client.get(f"/documents/{doc['id']}/print").text
    download = client.get(f"/documents/{doc['id']}/download")
    for shown in (doc["content"], page, download.text):
        assert not [s for s in SECRETS if s in shown]
    assert "class=\"contact\"" not in page and "Professional Experience" in page
    assert "freelance-resume" in download.headers["content-disposition"]


def test_an_employer_never_gets_the_freelance_resume(client, made):
    app_id, doc = made
    handoff = client.get(f"/applications/{app_id}/handoff").json()
    assert handoff["resume"] is None and any("No tailored resume" in w for w in handoff["warnings"])
    assert client.get(f"/applications/{app_id}/resume").status_code == 404
    assert client.get(f"/applications/{app_id}/match").json()["resume_version"] == 1     # measured on the only one there is

    _generate(client, app_id, "resume")
    _generate(client, app_id, "freelance_resume")
    docs = client.get(f"/applications/{app_id}/documents").json()
    assert sorted((d["kind"], d["version"]) for d in docs) == [("freelance_resume", 1), ("freelance_resume", 2), ("resume", 1)]
    usual = next(d for d in docs if d["kind"] == "resume")
    assert client.get(f"/applications/{app_id}/handoff").json()["resume"]["id"] == usual["id"]
    assert SECRETS[0] in client.get(f"/documents/{usual['id']}/print").text                # the usual one is unchanged
    ready = next(a for a in client.get("/applications").json() if a["id"] == app_id)["documents_ready"]
    assert set(ready) == {"resume", "freelance_resume"}


def test_contact_details_cannot_be_typed_back_in(client, made):
    _, doc = made
    resume = json.loads(doc["content"])
    resume["contact"] = {"email": SECRETS[0]}
    saved = client.post(f"/documents/{doc['id']}/versions", json={"content": json.dumps(resume)})
    assert saved.status_code == 201 and saved.json()["kind"] == "freelance_resume"
    assert json.loads(saved.json()["content"])["contact"] == {}
    resume["summary"] += " Write to me at someone.else@example.org."
    refused = client.post(f"/documents/{doc['id']}/versions", json={"content": json.dumps(resume)})
    assert refused.status_code == 409 and "someone.else@example.org" in refused.text
    section = client.post(f"/documents/{doc['id']}/section", json={"section": "summary", "text": "Call me on 416-555-0100.", "save": True})
    assert section.status_code == 409 and "416-555-0100" in section.text


def test_the_ai_is_never_given_the_contact_details(private_profile):
    clean = freelance.profile_without_contact(Profile.model_validate(private_profile))
    text = clean.model_dump_json()
    assert not [s for s in SECRETS if s in text]
    assert "Published the pytest helpers for three teams." in text and clean.full_name == private_profile["full_name"]


@pytest.mark.parametrize("text", [
    "Tested ASP.NET, Node.js and socket.io services on GitHub and GitLab.", "Cut the run from 120 to 45 minutes in 2023 - 2024.",
    "Processed 1,250,000 records; p95 200 300 ms.", "Used Kubernetes 1.36.2 with GitHub Actions."])
def test_ordinary_technical_text_is_left_alone(text):
    assert freelance._clean(text, []) == text


def test_a_clean_resume_passes_and_a_link_in_an_achievement_does_not(profile_data):
    resume, profile = big_resume(), Profile.model_validate(profile_data)
    freelance.ensure_no_contact(resume, profile)
    assert "class=\"contact\"" not in resume_render.render(resume, "QA", "Client (fictional)")
    resume.achievements = ["Speaker, see www.example.com/talk"]
    with pytest.raises(ConflictError):
        freelance.ensure_no_contact(resume, profile)
    assert isinstance(resume, tailoring.TailoredResume)
