import base64
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from app import database, gmail
from app.api import create_app

ORIGIN = "http://127.0.0.1:8000"
GMAIL_PATH = "/integrations/gmail"
ROLE = "Senior QA Engineer"
COMPANY = "Example Technologies Inc."


def message(subject="Thank you for applying to Example Technologies",
            body="We've received your application for the Sr. QA Engineer role.", minutes=0,
            sender="Example Technologies <noreply@recruiting.ashbyhq.com>", labels=None):
    stamp = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    return {
        "internalDate": str(int(stamp.timestamp() * 1000)),
        "labelIds": labels or ["INBOX"],
        "payload": {
            "headers": [{"name": "Subject", "value": subject}, {"name": "From", "value": sender}],
            "mimeType": "text/html",
            "body": {"data": base64.urlsafe_b64encode(f"<p>{body}</p>".encode()).decode().rstrip("=")},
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
            return {"messages": [{"id": "confirm"}], "nextPageToken": "next"}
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
        assert (check["confirmed"], check["checked"], check["error"]) == (1, 2, None)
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
