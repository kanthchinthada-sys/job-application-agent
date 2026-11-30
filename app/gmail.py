"""Read-only Gmail confirmation matching for a local workspace."""

import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
import sqlite3
import tempfile
import threading
import time
import unicodedata
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parseaddr
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx

from app import auto_apply, database, importers, repository
from app.observability import logger
from app.schemas import ApplicationStatus, ApplicationUpdate

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
POLL_SECONDS = 300
CONFIRMED = ApplicationStatus.submitted_confirmed
SUBJECTS = (
    "thank you for applying", "thanks for applying", "thank you for your application",
    "thank you for submitting your application",
    "received your application", "we have your application", "application received",
    "application successfully received", "application submitted", "application successfully submitted",
    "application confirmation", "application acknowledgement", "application acknowledgment",
    "application has been received", "application has been submitted", "application was received",
    "thank you for your interest",
)
QUERY = "newer_than:30d {" + " ".join(f'subject:"{term}"' for term in SUBJECTS) + "}"
UNRELATED = re.compile(
    r"^(?:re|fw|fwd)\s*:|\b(?:interview invitation|application update|not selected|"
    r"complete your application|application incomplete|application withdrawn|"
    r"unable to submit|action required|rejection|draft application)\b", re.I,
)
NOT_A_RECEIPT = re.compile(
    r"\b(?:we (?:will not|won t) (?:be )?mov(?:e|ing) forward|"
    r"we (?:have )?(?:decided|chosen) not to (?:move|proceed)|"
    r"we (?:have )?(?:decided|chosen) to (?:move|proceed) (?:forward )?with other|"
    r"you (?:were|have) not (?:been )?selected|unsuccessful application|"
    r"(?:your )?application (?:is incomplete|has been withdrawn)|"
    r"please (?:complete|finish|submit) your application|invite you to (?:an |a )?interview)\b"
)
ATS_DOMAINS = (
    "ashbyhq.com", "bamboohr.com", "greenhouse.io", "icims.com", "jobvite.com",
    "lever.co", "myworkday.com", "myworkdayjobs.com", "smartrecruiters.com",
    "taleo.net", "workable.com", "workday.com",
)


class GmailError(Exception):
    pass


@dataclass(frozen=True)
class OAuthClient:
    client_id: str
    client_secret: str

    def credentials(self):
        return {"client_id": self.client_id, "client_secret": self.client_secret}


@dataclass(frozen=True)
class PendingConsent:
    state: str
    verifier: str
    redirect_uri: str
    expires_at: float


def _request(client, method, url, **options) -> dict:
    try:
        response = client.request(method, url, **options)
        if url == TOKEN_URL and response.status_code == 400:
            if response.json().get("error") == "invalid_grant":
                raise GmailError("Google authorization expired or was revoked. Reconnect Gmail.")
        response.raise_for_status()
        data = response.json()
        if isinstance(data, dict):
            return data
    except (httpx.HTTPError, ValueError, AttributeError):
        pass
    raise GmailError("Could not reach Gmail or access this mailbox. Try again or reconnect.")


def _normalized(value: str) -> str:
    value = unicodedata.normalize("NFKD", value.casefold())
    value = "".join(letter for letter in value if not unicodedata.combining(letter))
    value = re.sub(r"[^\w]+|_", " ", value).strip()
    return re.sub(r"\b(sr|jr)\b", lambda match: {"sr": "senior", "jr": "junior"}[match[0]], value)


def _contains(text: str, phrase: str) -> bool:
    return bool(phrase and f" {phrase} " in f" {text} ")


def _domain_matches(host: str, domain: str) -> bool:
    return bool(domain and (host == domain or host.endswith("." + domain)))


def _read_body(part: dict) -> str:
    kind = part.get("mimeType")
    if part.get("filename"):
        return ""
    parts = part.get("parts", [])
    if kind == "multipart/alternative":
        # A plain-text alternative has the same content as HTML.
        parts = sorted(parts, key=lambda child: child.get("mimeType") != "text/plain")
        for child in parts:
            if text := _read_body(child):
                return text
        return ""
    if kind and kind.startswith("multipart/"):
        return "\n".join(_read_body(child) for child in parts[:20])[:12000]
    if kind not in {"text/plain", "text/html"}:
        return ""
    data = part.get("body", {}).get("data", "")[:64000]
    try:
        decoded = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")
    except ValueError:
        return ""
    return (importers.html_to_text(decoded) if kind == "text/html" else decoded)[:12000]


@dataclass(frozen=True)
class Confirmation:
    message_id: str
    subject: str
    sender_name: str
    sender_domain: str
    received: datetime
    body: str

    @classmethod
    def from_message(cls, message_id: str, message: dict):
        if set(message.get("labelIds", ())) & {"SENT", "SPAM", "TRASH", "DRAFT"}:
            return None
        payload = message.get("payload", {})
        headers = {item["name"].lower(): item["value"] for item in payload.get("headers", [])}
        subject = " ".join(headers.get("subject", "").split())[:500]
        subject_text = _normalized(subject)
        if UNRELATED.search(subject) or not any(_contains(subject_text, phrase) for phrase in SUBJECTS):
            return None
        sender, address = parseaddr(headers.get("from", ""))
        _, separator, domain = address.lower().rpartition("@")
        if not separator or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", domain):
            return None
        try:
            received = datetime.fromtimestamp(int(message["internalDate"]) / 1000, timezone.utc)
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            return None
        body = _read_body(payload) or message.get("snippet", "")
        body_text = _normalized(body)
        if NOT_A_RECEIPT.search(body_text):
            return None
        if _contains(subject_text, "thank you for your interest"):
            if not any(_contains(body_text, term) for term in SUBJECTS[:-1]):
                return None
        return cls(message_id, subject, sender, domain, received, body)

    def record(self, conn: sqlite3.Connection, mailbox: str) -> str:
        subject = _normalized(self.subject)
        subject_details = [_normalized(piece) for piece in re.split(r":\s+|\s+[–—-]\s+", self.subject)[1:]]
        body_lines = [_normalized(line) for line in self.body.splitlines()]
        text = " ".join((_normalized(self.sender_name), subject, *body_lines))
        is_ats = any(_domain_matches(self.sender_domain, domain) for domain in ATS_DOMAINS)
        domain_labels = self.sender_domain.split(".")
        domain_brand = domain_labels[-2]
        if len(domain_labels) > 2 and len(domain_labels[-1]) == 2 and domain_brand in {"co", "com", "org", "net"}:
            domain_brand = domain_labels[-3]
        matches = []
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute(
                "SELECT 1 FROM gmail_confirmation_receipts WHERE mailbox=? AND message_id=?",
                (mailbox, self.message_id),
            ).fetchone():
                return "already_recorded"
            rows = conn.execute(
                """SELECT a.id, a.status, a.created_at, j.title, j.company, j.source_url,
                          j.employer_apply_url, r.state AS run_state
                     FROM applications a JOIN jobs j ON j.id = a.job_id
                     LEFT JOIN auto_apply_runs r ON r.application_id = a.id"""
            )
            for row in rows:
                created = datetime.fromisoformat(row["created_at"])
                if created.astimezone(timezone.utc) > self.received:
                    continue
                company = re.sub(r"\b(?:inc|incorporated|corp|corporation|ltd|limited|llc|plc|gmbh)$", "",
                                 _normalized(row["company"])).strip()
                if len(company) < 2 or company in {"unknown", "confidential", "employer"}:
                    continue
                employer_hosts = {
                    (urlsplit(url).hostname or "").removeprefix("www.")
                    for url in (row["employer_apply_url"], row["source_url"]) if url
                }
                explicit_company = _contains(text, company)
                brand = company.replace(" ", "")
                domain_company = brand == domain_brand or any(
                    _domain_matches(self.sender_domain, host) for host in employer_hosts
                )
                if not (explicit_company if is_ats else domain_company):
                    continue
                title = _normalized(row["title"])
                if title and any(
                    line in {title, f"position {title}", f"job title {title}", f"job {title}", f"role {title}"}
                    or re.search(
                        rf"\b(?:for|to|as|in|position|role) (?:the |a |our )?{re.escape(title)}"
                        rf"(?: (?:role|position|job|opening|at|with)\b|$)", line,
                    )
                    for line in [subject, *subject_details, *body_lines]
                ):
                    matches.append(row)
            if len(matches) != 1:
                return "ambiguous" if matches else "unmatched"
            match = matches[0]
            app = repository.get_application(conn, match["id"])
            if CONFIRMED not in app.allowed_next or match["run_state"] in auto_apply.ACTIVE:
                return "ineligible"
            repository.update_application(conn, app.id, ApplicationUpdate(
                status=CONFIRMED,
                submission_confirmation=f'Gmail · {self.received:%Y-%m-%d} (UTC) · {self.sender_domain} · {self.subject}',
                event_note="Submission confirmed by a matching Gmail confirmation email",
            ), commit=False)
            conn.execute("INSERT INTO gmail_confirmation_receipts VALUES (?, ?)", (mailbox, self.message_id))
        return "confirmed"


class GmailSync:
    def __init__(self, db_path: Path, accounts: bool):
        self.db_path = db_path.resolve()
        self.accounts = accounts
        self.client_file = Path(os.getenv("GMAIL_OAUTH_CLIENT_FILE") or self.db_path.parent / "gmail-client.json")
        self._guard = threading.Lock()
        self._locks: dict[Path, threading.Lock] = {}
        self._pending: dict[Path, PendingConsent] = {}
        self._results: dict[Path, dict] = {}

    @staticmethod
    def _connection_file(path: Path) -> Path:
        return path.with_suffix(".gmail-connection.json")

    def _lock(self, path: Path):
        with self._guard:
            return self._locks.setdefault(path, threading.Lock())

    def _client(self) -> OAuthClient:
        try:
            client = json.loads(self.client_file.read_text(encoding="utf-8"))["installed"]
            if client["client_id"].endswith(".apps.googleusercontent.com") and client["client_secret"]:
                return OAuthClient(client["client_id"], client["client_secret"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        raise GmailError("Add a Google Desktop OAuth client file to enable Gmail integration.")

    def _connection(self, path: Path) -> dict:
        try:
            data = json.loads(self._connection_file(path).read_text(encoding="utf-8"))
            if isinstance(data["email"], str) and isinstance(data["refresh_token"], str):
                return data
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return {}

    def status(self, path: Path) -> dict:
        try:
            self._client()
            configured = True
        except GmailError:
            configured = False
        path = path.resolve()
        return {"configured": configured, "email": self._connection(path).get("email"),
                "last_check": self._results.get(path)}

    def start(self, path: Path, redirect_uri: str) -> str:
        client = self._client()
        pending = PendingConsent(secrets.token_urlsafe(32), secrets.token_urlsafe(48), redirect_uri, time.monotonic() + 600)
        with self._guard:
            self._pending[path.resolve()] = pending
        challenge = base64.urlsafe_b64encode(hashlib.sha256(pending.verifier.encode()).digest()).decode().rstrip("=")
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
            "client_id": client.client_id, "redirect_uri": redirect_uri, "response_type": "code",
            "scope": SCOPE, "access_type": "offline", "prompt": "consent select_account",
            "state": pending.state, "code_challenge": challenge, "code_challenge_method": "S256",
        })

    def finish(self, path: Path, redirect_uri: str, state: str, code: str | None) -> None:
        path = path.resolve()
        with self._lock(path), httpx.Client(timeout=12, trust_env=False) as client:
            with self._guard:
                pending = self._pending.get(path)
                if (not pending or pending.expires_at < time.monotonic() or pending.redirect_uri != redirect_uri
                        or not secrets.compare_digest(pending.state, state)):
                    raise GmailError("Gmail sign-in expired. Open Profile and try connecting again.")
                self._pending.pop(path)
            if not code:
                raise GmailError("Gmail authorization was cancelled.")
            token = _request(client, "POST", TOKEN_URL, data={
                **self._client().credentials(), "code": code, "code_verifier": pending.verifier,
                "redirect_uri": redirect_uri, "grant_type": "authorization_code",
            })
            if SCOPE not in token.get("scope", "").split() or not token.get("refresh_token") or not token.get("access_token"):
                raise GmailError("Google did not grant ongoing read-only Gmail access. Reconnect and allow Gmail access.")
            profile = _request(client, "GET", f"{GMAIL}/profile",
                               headers={"Authorization": f"Bearer {token['access_token']}"})
            email = profile.get("emailAddress")
            if not isinstance(email, str) or "@" not in email:
                raise GmailError("Google did not return a mailbox address.")
            with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as handle:
                temporary = Path(handle.name)
                try:
                    json.dump({"email": email.lower(), "refresh_token": token["refresh_token"]}, handle)
                    handle.close()
                    temporary.replace(self._connection_file(path))
                finally:
                    temporary.unlink(missing_ok=True)
            self._results.pop(path, None)

    def disconnect(self, path: Path) -> None:
        path = path.resolve()
        with self._lock(path), self._guard:
            self._pending.pop(path, None)
            self._connection_file(path).unlink(missing_ok=True)
            self._results.pop(path, None)

    def check(self, path: Path) -> dict:
        path = path.resolve()
        lock = self._lock(path)
        if not lock.acquire(blocking=False):
            raise GmailError("A Gmail check is already running.")
        try:
            connection = self._connection(path)
            if not connection:
                raise GmailError("Connect Gmail first.")
            result = {"at": datetime.now(timezone.utc).isoformat(), "checked": 0,
                      "confirmed": 0, "ambiguous": 0, "error": None}
            try:
                self._check_mail(path, connection, result)
            except GmailError as exc:
                result["error"] = str(exc)
            except (OSError, sqlite3.Error):
                logger.warning("Gmail check could not read or update the local workspace")
                result["error"] = "Could not update the local application tracker. Try again."
            self._results[path] = result
            return result
        finally:
            lock.release()

    def _check_mail(self, path: Path, connection: dict, result: dict) -> None:
        with closing(database.connect(path)) as db, httpx.Client(timeout=12, trust_env=False) as client:
            if not db.execute(
                "SELECT 1 FROM applications WHERE status IN "
                "('preparing', 'ready_for_review', 'submission_attempted', 'submission_uncertain') LIMIT 1"
            ).fetchone():
                return
            token = _request(client, "POST", TOKEN_URL, data={
                **self._client().credentials(), "refresh_token": connection["refresh_token"],
                "grant_type": "refresh_token",
            })
            if not token.get("access_token"):
                raise GmailError("Google did not issue a Gmail access token. Reconnect Gmail.")
            headers = {"Authorization": f"Bearer {token['access_token']}"}
            params = {"q": QUERY, "maxResults": 25}
            for _ in range(4):
                page = _request(client, "GET", f"{GMAIL}/messages", params=params, headers=headers)
                for summary in page.get("messages", []):
                    message_id = summary.get("id", "")
                    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", message_id):
                        continue
                    if db.execute(
                        "SELECT 1 FROM gmail_confirmation_receipts WHERE mailbox=? AND message_id=?",
                        (connection["email"], message_id),
                    ).fetchone():
                        continue
                    message = _request(client, "GET", f"{GMAIL}/messages/{message_id}", headers=headers,
                                       params={"format": "full"})
                    result["checked"] += 1
                    confirmation = Confirmation.from_message(message_id, message)
                    if confirmation:
                        outcome = confirmation.record(db, connection["email"])
                        if outcome in {"confirmed", "ambiguous"}:
                            result[outcome] += 1
                if not page.get("nextPageToken"):
                    break
                params["pageToken"] = page["nextPageToken"]

    async def run(self) -> None:
        while True:
            paths = (self.db_path.parent / "users").glob("*/job_agent.db") if self.accounts else (self.db_path,)
            for path in paths:
                if not self._connection_file(path).is_file():
                    continue
                try:
                    await asyncio.to_thread(self.check, path)
                except GmailError:
                    continue  # manual check already running, or disconnected
                except Exception:
                    logger.warning("Unexpected Gmail check failure")
            await asyncio.sleep(POLL_SECONDS)
