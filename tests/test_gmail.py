import base64
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from app import database, gmail
from app.api import create_app

ORIGIN = "http://127.0.0.1:8000"
GMAIL_PATH = "/integrations/gmail"
ROLE = "Senior QA Engineer"
COMPANY = "Example Technologies Inc."


def message(subject="Thank you for applying to Example Technologies",
            body="We've received your application for the Sr. QA Engineer role.", minutes=0,
            sender="Example Technologies <noreply@recruiting.ashbyhq.com>", labels=None, plain=False):
    stamp = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    content = body if plain else f"<p>{body}</p>"
    return {
        "internalDate": str(int(stamp.timestamp() * 1000)),
        "labelIds": labels or ["INBOX"],
        "payload": {
            "headers": [{"name": "Subject", "value": subject}, {"name": "From", "value": sender}],
            "mimeType": "text/plain" if plain else "text/html",
            "body": {"data": base64.urlsafe_b64encode(content.encode()).decode().rstrip("=")},
        },
    }


def test_gmail_connection_and_import(db_path, fake_llm, job_data, monkeypatch):
    client_file = db_path.parent / "gmail-client.json"
    client_file.write_text(json.dumps({"installed": {"client_id": "test.apps.googleusercontent.com",
                                                       "client_secret": "test-only"}}))
    monkeypatch.setenv("GMAIL_OAUTH_CLIENT_FILE", str(client_file))
    app = create_app(db_path, llm=fake_llm, accounts=True)
    redirect_uri = f"{ORIGIN}{GMAIL_PATH}/callback"
    authorization_query = {}

    def provider(client, method, url, **options):
        if url == gmail.TOKEN_URL:
            assert method == "POST"
            data = options["data"]
            if data["grant_type"] == "refresh_token":
                assert data["refresh_token"] == "refresh"
                return {"access_token": "bearer"}
            assert data["redirect_uri"] == redirect_uri
            assert data["code"] == "sample-code"
            challenge = base64.urlsafe_b64encode(hashlib.sha256(data["code_verifier"].encode()).digest())
            assert challenge.decode().rstrip("=") == authorization_query["code_challenge"][0]
            return {"access_token": "bearer", "refresh_token": "refresh", "scope": gmail.SCOPE}
        assert options["headers"] == {"Authorization": "Bearer bearer"}
        if url.endswith("/profile"):
            return {"emailAddress": "fictional@example.com"}
        if url.endswith("/messages"):
            assert "subject:" in options["params"]["q"]
            if options["params"].get("pageToken"):
                return {"messages": [{"id": "not_a_receipt"}]}
            return {"messages": [{"id": "unavailable"}, {"id": "confirm"}], "nextPageToken": "next"}
        if url.endswith("/unavailable"):
            raise gmail.GmailMessageUnavailable("The message was removed.")
        if url.endswith("/confirm"):
            return message()
        if url.endswith("/not_a_receipt"):
            return message(body=f"Thank you for applying for the {ROLE} role. We will not move forward.")
        raise AssertionError(url)

    monkeypatch.setattr(gmail, "_request", provider)
    with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 12345), headers={"Origin": ORIGIN}) as client:
        assert client.get(GMAIL_PATH + "/callback").status_code == 200
        assert client.post(GMAIL_PATH + "/check").status_code == 401
        assert client.post("/auth/register", json={"username": "test-user", "password": "example-password"}).is_success
        response = client.post(GMAIL_PATH + "/connect", headers={"Origin": "https://example.test"})
        assert response.status_code == 403
        assert client.get(GMAIL_PATH).json() == {"configured": True, "email": None, "last_check": None}
        job = client.post("/jobs", json={**job_data, "title": ROLE, "company": COMPANY}).json()
        application = client.post("/applications", json={"job_id": job["id"]}).json()
        auth_url = client.post(GMAIL_PATH + "/connect").json()["authorization_url"]
        authorization_query = parse_qs(urlsplit(auth_url).query)
        assert authorization_query["scope"] == [gmail.SCOPE]
        assert authorization_query["code_challenge_method"] == ["S256"]
        assert client.post(GMAIL_PATH + "/complete", json={"state": "wrong", "code": "sample-code"}).status_code == 400
        consent = {"state": authorization_query["state"][0], "code": "sample-code"}
        assert client.post(GMAIL_PATH + "/complete", json=consent).is_success
        assert client.post(GMAIL_PATH + "/complete", json=consent).status_code == 400
        workspace = next(db_path.parent.glob("users/*/job_agent.gmail-connection.json"))
        if os.name != "nt":
            assert workspace.stat().st_mode & 0o777 == 0o600
        assert client.get(GMAIL_PATH).json()["email"] == "fictional@example.com"
        check = client.post(GMAIL_PATH + "/check").json()
        assert (check["confirmed"], check["checked"], check["skipped"], check["error"]) == (1, 2, 1, None)
        state = client.get(f"/applications/{application['id']}").json()
        assert state["status"] == "submitted_confirmed"
        assert state["submission_confirmation"].endswith("Thank you for applying to Example Technologies")
        assert "Gmail" in state["history"][-1]["note"]
        assert state["submitted_resume_id"] is None
        assert client.post(GMAIL_PATH + "/check").json()["confirmed"] == 0
        assert client.post(GMAIL_PATH + "/disconnect").is_success
        assert not workspace.exists()
        assert client.get(GMAIL_PATH).json()["email"] is None


def test_unmatched_ambiguous_and_duplicate_messages(client, db_path, make_job):
    def add_application():
        job = make_job(title=ROLE, company=COMPANY)
        return client.post("/applications", json={"job_id": job["id"]}).json()["id"]

    first = add_application()
    with database.connect(db_path) as conn:
        mailbox = "test@example.com"
        assert gmail.Confirmation.from_message("old", message(minutes=-1)).record(conn, mailbox) == "unmatched"
        assert gmail.Confirmation.from_message("wrong", message(sender="Unknown <sample@example.net>")).record(
            conn, mailbox) == "unmatched"
        assert gmail.Confirmation.from_message("role", message(body="For the Senior QA Engineer Lead role.")).record(
            conn, mailbox) == "unmatched"
        assert gmail.Confirmation.from_message("draft", message(labels=["DRAFT"])) is None
        assert gmail.Confirmation.from_message("reply", message(subject="Re: Application received")) is None
        assert gmail.Confirmation.from_message("rejection", message(
            body=f"Thank you for applying for the {ROLE} role. We have chosen to move forward with other candidates."
        )) is None

        # A previously matched message survives both a repeated scan and a reconnect.
        confirmation = gmail.Confirmation.from_message("confirm", message())
        conn.execute("INSERT INTO auto_apply_runs VALUES (?, 'target', 'token', 'submitting', '{}', '')", (first,))
        conn.commit()
        assert confirmation.record(conn, mailbox) == "ineligible"
        conn.execute("UPDATE auto_apply_runs SET state = 'needs_you' WHERE application_id=?", (first,))
        conn.commit()
        # A paused form can have been finished manually in the employer portal.
        assert confirmation.record(conn, mailbox) == "confirmed"
        assert confirmation.record(conn, mailbox) == "already_recorded"

        # Even when one of the two similar jobs is already confirmed, do not infer the receipt is for the other job.
        second = add_application()
        confirmation = gmail.Confirmation.from_message("another", message())
        assert confirmation.record(conn, mailbox) == "ambiguous"
        assert client.get(f"/applications/{second}").json()["status"] == "preparing"


def test_linkedin_sent_confirmation_matches_the_latest_copy_of_the_same_posting(client, db_path, make_job):
    description = ("Improve automated checkout verification and support engineers investigating the results. "
                   "Maintain repeatable suites that exercise payment workflows in test environments.")
    fields = {"title": ROLE, "company": COMPANY, "description": description}
    original = make_job(**fields, source_url="https://www.linkedin.com/jobs/search-results/?currentJobId=1234567890")
    duplicate = make_job(**{**fields, "description": "About the job\n" + description}, source_url=None)
    distinct = make_job(**{**fields, "description": "Write regression tests for a different inventory system."},
                        source_url="https://www.linkedin.com/jobs/view/9876543210/")
    original_app, duplicate_app, distinct_app = [client.post("/applications", json={"job_id": job["id"]})
                                                .raise_for_status().json()["id"] for job in (original, duplicate, distinct)]
    subject = "Jordan, your application was sent to Example Technologies"
    body = (f"Your application was sent to Example Technologies\n\n{ROLE}\nExample Technologies\nCanada\n"
            "View job: https://www.linkedin.com/comm/jobs/view/1234567890/\n\n"
            "More jobs for you\nTest Lead\nAnother Company\n"
            "View job: https://www.linkedin.com/comm/jobs/view/9876543210/")
    sender = "LinkedIn <noreply@linkedin.com>"
    parsed = gmail.Confirmation.from_message("sent", message(subject=subject, body=body, sender=sender, plain=True))
    assert "subject:\"your application was sent to\"" in gmail.QUERY
    assert parsed.details.posting_id == "1234567890"
    with database.connect(db_path) as conn:
        assert parsed.record(conn, "test@example.com") == "confirmed"
        replay = gmail.Confirmation.from_message("duplicate", message(subject=subject, body=body, sender=sender, plain=True))
        assert replay.record(conn, "test@example.com") == "ineligible"
    assert client.get(f"/applications/{duplicate_app}").json()["status"] == "submitted_confirmed"
    for app_id in (original_app, distinct_app):
        assert client.get(f"/applications/{app_id}").json()["status"] == "preparing"


def test_workday_created_confirmation_matches_a_payments_brand_and_exact_role(client, db_path, make_job):
    job = make_job(company="Fictional Payments", title="Forward Deployed Engineer")
    application = client.post("/applications", json={"job_id": job["id"]}).raise_for_status().json()
    subject = ("A Job Application has been created for the position of Forward Deployed Engineer "
               "at Fictional Payment Processing - Canada")
    body = "A Job Application has been created on your behalf. Create an account to track its progress."
    assert gmail.Confirmation.from_message("fake", message(subject=subject, body=body)) is None
    sender = "Recruiting <noreply@myworkday.com>"
    assert gmail.Confirmation.from_message("incomplete", message(
        subject=subject, body="Please finish your application before the deadline.", sender=sender)) is None
    parsed = gmail.Confirmation.from_message("created", message(subject=subject, body=body, sender=sender))
    assert "subject:\"job application has been created\"" in gmail.QUERY
    with database.connect(db_path) as conn:
        assert parsed.record(conn, "test@example.com") == "confirmed"
    assert client.get(f"/applications/{application['id']}").json()["status"] == "submitted_confirmed"


@pytest.mark.parametrize("body,sender", [
    (f"Thank you for applying to our role of {ROLE} at Example Technologies!",
     "Hiring <noreply@exampletechnologies.teamtailor-mail.com>"),
    (f"Thank you for applying to the {ROLE} (ET - Canada/US) role at Example Technologies!",
     "Hiring <noreply@ashbyhq.com>"),
])
def test_receipts_with_platform_senders_and_location_qualifiers(client, db_path, make_job, body, sender):
    job = make_job(company=COMPANY, title=ROLE)
    app = client.post("/applications", json={"job_id": job["id"]}).raise_for_status().json()
    parsed = gmail.Confirmation.from_message("receipt", message(
        subject="We have received your application!", body=body, sender=sender))
    with database.connect(db_path) as conn:
        assert parsed.record(conn, "test@example.com") == "confirmed"
    assert client.get(f"/applications/{app['id']}").json()["status"] == "submitted_confirmed"


def test_authenticated_company_only_receipt_requires_a_unique_recent_application(client, db_path, make_job):
    def add(title):
        job = make_job(company=COMPANY, title=title)
        return client.post("/applications", json={"job_id": job["id"]}).raise_for_status().json()["id"]

    def receipt(message_id, body="Thank you for applying to Example Technologies!", authenticate=True):
        email = message(subject="Thank you for applying to Example Technologies!", body=body)
        if authenticate:
            email["payload"]["headers"].append({"name": "Authentication-Results",
                "value": "mx.google.com; dmarc=pass (p=reject) header.from=ashbyhq.com"})
        return gmail.Confirmation.from_message(message_id, email)

    first = add(ROLE)
    with database.connect(db_path) as conn:
        assert receipt("unauthenticated", authenticate=False).record(conn, "test@example.com") == "unmatched"
        other_role = receipt("wrong-role", "Thank you for applying to the Frontend Developer role at Example Technologies!")
        assert other_role.record(conn, "test@example.com") == "unmatched"
        conn.execute("UPDATE applications SET created_at=? WHERE id=?",
                     ((datetime.now(timezone.utc) - timedelta(days=2)).isoformat(), first))
        conn.commit()
        assert receipt("outside-window").record(conn, "test@example.com") == "unmatched"
        conn.execute("UPDATE applications SET created_at=? WHERE id=?",
                     ((datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(), first))
        conn.commit()
        assert receipt("confirmed").record(conn, "test@example.com") == "confirmed"
        second = add("Engineering Manager")
        assert receipt("ambiguous").record(conn, "test@example.com") == "ambiguous"
    assert client.get(f"/applications/{first}").json()["status"] == "submitted_confirmed"
    assert client.get(f"/applications/{second}").json()["status"] == "preparing"


@pytest.mark.parametrize("subject,body,domain", [
    ("Thank you for applying to Example Technologies",
     f"We received your application for {ROLE}, and we’ll review it shortly.", "us.greenhouse-mail.io"),
    ("Your application for a position at [Example Technologies]",
     f"We received your application for the {ROLE} role at Example Technologies.", "exampletechnologies.com"),
    ("Thank you for applying at Example Technologies",
     "Thank you for applying at Example Technologies!", "app.bamboohr.com"),
    ("You’re In – Let’s Take the Next Step Together",
     "Thanks for applying at Example Technologies. We’ve set up a My Application page for you. "
     "Use it to follow your application.", "exampletechnologies.com"),
])
def test_additional_receipt_templates_confirm_matching_saved_roles(client, db_path, make_job, subject, body, domain):
    job = make_job(company=COMPANY, title=ROLE)
    app = client.post("/applications", json={"job_id": job["id"]}).raise_for_status().json()
    email = message(subject=subject, body=body, sender=f"Hiring <noreply@{domain}>")
    email["payload"]["headers"].append({"name": "Authentication-Results",
        "value": f"mx.google.com; dmarc=pass (p=reject) header.from={domain}"})
    parsed = gmail.Confirmation.from_message("receipt", email)
    with database.connect(db_path) as conn:
        assert parsed.record(conn, "test@example.com") == "confirmed"
    assert client.get(f"/applications/{app['id']}").json()["status"] == "submitted_confirmed"


def test_tracking_invite_and_generic_application_subject_need_positive_body_evidence():
    for subject in ("Let's Take the Next Step Together", "Your application for a position at Example Technologies"):
        assert gmail.Confirmation.from_message("invite", message(
            subject=subject, body="Please create a candidate profile to learn more about the role.")) is None


def test_authenticated_role_receipt_can_match_job_saved_after_applying(client, db_path, make_job):
    job = make_job(title=ROLE, company=COMPANY)
    app = client.post("/applications", json={"job_id": job["id"]}).raise_for_status().json()
    subject = "Your application to Example Technologies"
    email = message(subject=subject, body=f"We received your job application for the {ROLE} role.",
                    minutes=-10)
    assert gmail.Confirmation.from_message("untrusted", email) is None
    email["payload"]["headers"].append(
        {"name": "Authentication-Results", "value": "mx.google.com; dmarc=pass header.from=ashbyhq.com"}
    )
    receipt = gmail.Confirmation.from_message("exact", email)
    assert receipt is not None
    with database.connect(db_path) as conn:
        assert receipt.record(conn, "test@example.com") == "confirmed"
    assert client.get(f"/applications/{app['id']}").json()["status"] == "submitted_confirmed"


def test_company_only_receipt_ignores_an_older_application_at_same_employer(client, db_path, make_job):
    previous = make_job(title="Previous Engineering Role", company=COMPANY)
    previous_app = client.post("/applications", json={"job_id": previous["id"]}).raise_for_status().json()
    recent = make_job(title=ROLE, company=COMPANY)
    recent_app = client.post("/applications", json={"job_id": recent["id"]}).raise_for_status().json()
    email = message(body="Thank you for applying to Example Technologies!")
    email["payload"]["headers"].append(
        {"name": "Authentication-Results", "value": "mx.google.com; dmarc=pass header.from=ashbyhq.com"}
    )
    receipt = gmail.Confirmation.from_message("company-only", email)
    with database.connect(db_path) as conn:
        conn.execute("UPDATE applications SET created_at=? WHERE id=?",
                     ((datetime.now(timezone.utc) - timedelta(days=3)).isoformat(), previous_app["id"]))
        conn.commit()
        assert receipt.record(conn, "test@example.com") == "confirmed"
    assert client.get(f"/applications/{recent_app['id']}").json()["status"] == "submitted_confirmed"
    assert client.get(f"/applications/{previous_app['id']}").json()["status"] == "preparing"


def test_requisition_id_in_receipt_does_not_hide_job_title(client, db_path, make_job):
    job = make_job(title=ROLE, company=COMPANY)
    app = client.post("/applications", json={"job_id": job["id"]}).raise_for_status().json()
    receipt = gmail.Confirmation.from_message("requisition", message(
        subject="Thank You for Your Application", sender="Recruiting <noreply@talent.icims.com>",
        body=f"Thank you for your recent application to the {ROLE} (2026-2231) position at {COMPANY}.",
    ))
    with database.connect(db_path) as conn:
        assert receipt.record(conn, "test@example.com") == "confirmed"
    assert client.get(f"/applications/{app['id']}").json()["status"] == "submitted_confirmed"
