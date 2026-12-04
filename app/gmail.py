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
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from app import auto_apply, database, importers, repository
from app.observability import logger
from app.schemas import ApplicationStatus, ApplicationUpdate

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
POLL_SECONDS = 300
HISTORY_DAYS = 90
RECEIPT_BEFORE_SAVE = timedelta(hours=48)
CONFIRMED = ApplicationStatus.submitted_confirmed
LINKEDIN_SENT = "your application was sent to"
WORKDAY_CREATED = "job application has been created"
APPLICATION_AT = "your application for a position at"
TRACKING_READY = "take the next step together"
SUBJECTS = (
    "thank you for applying", "thanks for applying", "thank you for your application", "thanks for your application",
    "thank you for submitting your application",
    "received your application", "we have your application", "application received",
    "application successfully received", "application submitted", "application successfully submitted",
    "application confirmation", "application acknowledgement", "application acknowledgment",
    "application has been received", "application has been submitted", "application was received",
    "application has been successfully submitted", "application has been successfully received",
    "received your job application", "application is confirmed",
    LINKEDIN_SENT, WORKDAY_CREATED, APPLICATION_AT, TRACKING_READY,
    "thank you for your interest",
)
_GENERIC_SUBJECTS = ("your application to", "your application with", "application for", "job application")
_SUBJECT_QUERY = "{" + " ".join(f'subject:"{term}"' for term in (*SUBJECTS, *_GENERIC_SUBJECTS)) + "}"
QUERY = f"newer_than:30d {_SUBJECT_QUERY}"
_RECEIPT_BODY = re.compile(
    r"\b(?:we (?:have )?(?:successfully )?received your (?:job )?application|"
    r"your (?:job )?application (?:has been |was |is )(?:successfully )?(?:submitted|received)|"
    r"(?:thank you|thanks) for (?:submitting your application|applying (?:for|to|at)))\b"
)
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
    r"we (?:have )?decided to pursue other candidates|we regret to inform you|"
    r"(?:your )?application (?:is incomplete|has been withdrawn)|"
    r"please (?:complete|finish|submit) your application|invite you to (?:an |a )?interview)\b"
)
ATS_DOMAINS = (
    "ashbyhq.com", "bamboohr.com", "greenhouse.io", "greenhouse-mail.io", "icims.com", "jobvite.com",
    "lever.co", "myworkday.com", "myworkdayjobs.com", "pinpoint.email", "smartrecruiters.com",
    "taleo.net", "teamtailor-mail.com", "workable.com", "workday.com",
)
WORKDAY_DOMAINS = ("myworkday.com", "myworkdayjobs.com", "workday.com")
_WORKDAY_RECEIPT = re.compile(
    r"^(?:a )?job application has been created for (?:the )?position of (?P<title>.+?) at (?P<company>.+)$",
    re.IGNORECASE,
)
_LINKEDIN_RECEIPT = re.compile(r"^(?:[^,]+,\s*)?your application was sent to (?P<company>.+)$", re.IGNORECASE)
_EMPLOYER_ONLY_SUBJECT = re.compile(
    r"^(?:thank you|thanks) for applying (?P<preposition>at|to) (?P<company>.+?)[.!]?$", re.IGNORECASE,
)
_ROLE_REFERENCE = re.compile(
    r"\b(?:(?:job title|role|position)\s*[:–—]|(?:role|position)\s+of\s+|"
    r"(?:applying|application)\s+(?:for|to)\s+(?:(?:the|our)\s+|[^.!?\r\n]{1,100}\s+(?:role|position|opening|job)\b))",
    re.IGNORECASE,
)
_LOCATION = r"(?:canada|united states(?: of america)?|u\.?s\.?(?:a\.?)?|remote|hybrid|on[ -]?site)"
_LOCATION_SUFFIX = re.compile(
    rf"\(\s*(?:(?:ET|PT|MT|CT|EST|EDT|PST|PDT|UTC|GMT)\s*[-–—]\s*)?"
    rf"{_LOCATION}(?:\s*[/,–—-]\s*{_LOCATION})*\s*\)", re.IGNORECASE,
)
_REQUISITION_SUFFIX = re.compile(
    r"\(\s*(?:\d{4}\s*-\s*\d{2,}|(?:req(?:uisition)?|job id|jr|r)[\s:#-]*\d{4,})\s*\)",
    re.IGNORECASE,
)



class GmailError(Exception):
    pass


class GmailMessageUnavailable(GmailError):
    """An individual search result could not be fetched."""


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
        if url.startswith(f"{GMAIL}/messages/") and response.status_code in {403, 404, 410}:
            raise GmailMessageUnavailable("Gmail could not open a message returned by search.")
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


def _company_key(name: str) -> str:
    return re.sub(r"\b(?:inc|incorporated|corp|corporation|ltd|limited|llc|plc|gmbh)$", "", _normalized(name)).strip()


def _workday_company_key(name: str) -> str:
    # Workday's hiring entity can end in a region and expand a payments brand to its legal name.
    company = re.sub(r"\s+[–—-]\s+Canada$", "", name, flags=re.IGNORECASE)
    return re.sub(r"\bpayments?(?: processing)?$", "payment", _company_key(company))


def _linkedin_job_id(url: str | None) -> str | None:
    if not url:
        return None
    try:
        parsed = urlsplit(url)
        if not _domain_matches(parsed.hostname or "", "linkedin.com"):
            return None
    except ValueError:
        return None
    if match := re.match(r"^/(?:comm/)?jobs/view/(?:[\w-]+-)?(\d{7,15})(?:/|$)", parsed.path):
        return match[1]
    if parsed.path.startswith("/jobs/search"):
        job = parse_qs(parsed.query).get("currentJobId", [""])[0]
        return job if re.fullmatch(r"\d{7,15}", job) else None
    return None


def _role_text(value: str) -> str:
    return _normalized(_REQUISITION_SUFFIX.sub(" ", _LOCATION_SUFFIX.sub(" ", value)))


def _authenticated_sender(headers: list[dict], domain: str) -> bool:
    result = next((item["value"] for item in headers if item["name"].lower() == "authentication-results"
                   and item["value"].lower().startswith("mx.google.com;")), "")
    match = re.search(r"(?:^|;)\s*dmarc=pass\b[^;]*\bheader\.from=([a-z0-9.-]+)", result, re.IGNORECASE)
    return bool(match and _domain_matches(domain, match[1].lower()))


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
class ReceiptDetails:
    company: str
    title: str
    provider: str
    posting_id: str | None = None

    def matches(self, company: str, title: str) -> bool:
        company_key = _workday_company_key if self.provider == "workday" else _company_key
        return company_key(self.company) == company_key(company) and _role_text(self.title) == _role_text(title)


@dataclass(frozen=True)
class Confirmation:
    message_id: str
    subject: str
    sender_name: str
    sender_domain: str
    received: datetime
    body: str
    details: ReceiptDetails | None = None
    authenticated: bool = False

    @classmethod
    def from_message(cls, message_id: str, message: dict):
        if set(message.get("labelIds", ())) & {"SENT", "SPAM", "TRASH", "DRAFT"}:
            return None
        payload = message.get("payload", {})
        message_headers = payload.get("headers", [])
        headers = {item["name"].lower(): item["value"] for item in message_headers}
        subject = " ".join(headers.get("subject", "").split())[:500]
        subject_text = _normalized(subject)
        known_subject = any(_contains(subject_text, phrase) for phrase in SUBJECTS)
        if UNRELATED.search(subject) or not (
            known_subject or any(_contains(subject_text, phrase) for phrase in _GENERIC_SUBJECTS)
        ):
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
        details = None
        if _contains(subject_text, LINKEDIN_SENT):
            if not _domain_matches(domain, "linkedin.com") or not (match := _LINKEDIN_RECEIPT.fullmatch(subject)):
                return None
            company = match["company"]
            head = re.split(r"(?im)^\s*view job\s*:?\s*", body, maxsplit=1)[0]
            link = re.search(r"(?im)^\s*view job\s*:\s*(https?://\S+)", body)
            lines = [line.strip() for line in head.splitlines() if line.strip()]
            if (len(lines) < 3 or not _contains(_normalized(lines[0]), LINKEDIN_SENT)
                    or _company_key(lines[2]) != _company_key(company)):
                return None
            details = ReceiptDetails(company, lines[1], "linkedin", _linkedin_job_id(link[1] if link else None))
            body = head
        elif _contains(subject_text, WORKDAY_CREATED):
            if not any(_domain_matches(domain, host) for host in WORKDAY_DOMAINS):
                return None
            if not (match := _WORKDAY_RECEIPT.fullmatch(subject)):
                return None
            details = ReceiptDetails(match["company"], match["title"], "workday")
        body_text = _normalized(body)
        if NOT_A_RECEIPT.search(body_text):
            return None
        authenticated = _authenticated_sender(message_headers, domain)
        if not known_subject and not (authenticated and _RECEIPT_BODY.search(body_text)):
            return None
        if _contains(subject_text, APPLICATION_AT) and not _contains(body_text, "received your application"):
            return None
        if _contains(subject_text, TRACKING_READY) and not (
            authenticated and _contains(body_text, "set up a my application page for you")
            and _contains(body_text, "follow your application")
        ):
            return None
        if _contains(subject_text, "thank you for your interest"):
            if not any(_contains(body_text, term) for term in SUBJECTS[:-1]):
                return None
        return cls(message_id, subject, sender, domain, received, body, details, authenticated)

    def record(self, conn: sqlite3.Connection, mailbox: str) -> str:
        subject = _role_text(self.subject)
        subject_details = [_role_text(piece) for piece in re.split(r":\s+|\s+[–—-]\s+", self.subject)[1:]]
        body_lines = [_role_text(line) for line in self.body.splitlines()]
        text = " ".join((_normalized(self.sender_name), subject, *body_lines))
        is_ats = any(_domain_matches(self.sender_domain, domain) for domain in ATS_DOMAINS)
        employer_only = None
        identifies_role = bool(_ROLE_REFERENCE.search(self.body))
        portal_ready = self.authenticated and not identifies_role and _contains(subject, TRACKING_READY)
        if is_ats and self.authenticated and not identifies_role and (match := _EMPLOYER_ONLY_SUBJECT.fullmatch(self.subject)):
            employer = _company_key(match["company"])
            if _contains(" ".join(body_lines), f"for applying {match['preposition'].casefold()} {employer}"):
                employer_only = employer
        domain_labels = self.sender_domain.split(".")
        domain_brand = domain_labels[-2]
        if len(domain_labels) > 2 and len(domain_labels[-1]) == 2 and domain_brand in {"co", "com", "org", "net"}:
            domain_brand = domain_labels[-3]
        matches, employer_matches = [], []
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute(
                "SELECT 1 FROM gmail_confirmation_receipts WHERE mailbox=? AND message_id=?",
                (mailbox, self.message_id),
            ).fetchone():
                return "already_recorded"
            rows = conn.execute(
                """SELECT a.id, a.status, a.created_at, j.title, j.company, j.source_url, j.description,
                          COALESCE(p.url, j.employer_apply_url) AS employer_apply_url, r.state AS run_state
                     FROM applications a JOIN jobs j ON j.id = a.job_id
                     LEFT JOIN application_portal_links p ON p.application_id = a.id
                     LEFT JOIN auto_apply_runs r ON r.application_id = a.id"""
            )
            for row in rows:
                created = datetime.fromisoformat(row["created_at"])
                pre_save = created.astimezone(timezone.utc) - self.received
                if pre_save > timedelta() and (not self.authenticated or pre_save > RECEIPT_BEFORE_SAVE):
                    continue
                company = _company_key(row["company"])
                if len(company) < 2 or company in {"unknown", "confidential", "employer"}:
                    continue
                if self.details:
                    if self.details.matches(row["company"], row["title"]):
                        matches.append(row)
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
                if timedelta(hours=-24) <= pre_save <= timedelta() and (
                    employer_only == company or portal_ready and explicit_company and domain_company
                ):
                    employer_matches.append(row)
                title = _role_text(row["title"])
                if title and any(
                    line in {title, f"position {title}", f"job title {title}", f"job {title}", f"role {title}"}
                    or re.search(
                        rf"\b(?:for|to|as|in|position(?: of)?|role(?: of)?) (?:the |a |our )?{re.escape(title)}"
                        rf"(?: (?:role|position|job|opening|at|with|and (?:we|our|you))\b|$)", line,
                    )
                    for line in [subject, *subject_details, *body_lines]
                ):
                    matches.append(row)
            if self.details and self.details.posting_id:
                matches = _linkedin_matches(matches, self.details.posting_id)
            note = "Submission confirmed by a matching Gmail confirmation email"
            if not matches and employer_matches:
                if len(employer_matches) != 1:
                    return "ambiguous"
                matches = employer_matches
                note = "Matched the employer's Gmail confirmation to your only recent saved application with them"
            if len(matches) != 1:
                return "ambiguous" if matches else "unmatched"
            match = matches[0]
            app = repository.get_application(conn, match["id"])
            if CONFIRMED not in app.allowed_next or match["run_state"] in auto_apply.ACTIVE:
                return "ineligible"
            repository.update_application(conn, app.id, ApplicationUpdate(
                status=CONFIRMED,
                submission_confirmation=f'Gmail · {self.received:%Y-%m-%d} (UTC) · {self.sender_domain} · {self.subject}',
                event_note=note,
            ), commit=False)
            conn.execute("INSERT INTO gmail_confirmation_receipts VALUES (?, ?)", (mailbox, self.message_id))
        return "confirmed"


def _linkedin_matches(rows, posting_id: str):
    """Prefer the original posting ID and recognize pasted copies of that exact description."""
    matching, unlinked = [], []
    for row in rows:
        saved_ids = {_linkedin_job_id(row[column]) for column in ("source_url", "employer_apply_url")} - {None}
        if posting_id in saved_ids:
            matching.append(row)
        elif not saved_ids:
            unlinked.append(row)
    if not matching:
        return unlinked

    def posting_text(row):
        return repository.posting_description_key(row["description"])

    descriptions = {text for row in matching if len(text := posting_text(row)) >= 100}
    same_posting = matching + [row for row in unlinked if posting_text(row) in descriptions]
    # The same saved posting may already be recorded as submitted under a different copy.
    recorded = [row for row in same_posting if row["status"] in {"submitted_confirmed", "interviewing", "offer", "rejected"}]
    return [max(recorded or same_posting, key=lambda row: datetime.fromisoformat(row["created_at"]))]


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

    def check(self, path: Path, *, backfill: bool = True) -> dict:
        path = path.resolve()
        lock = self._lock(path)
        if not lock.acquire(blocking=False):
            raise GmailError("A Gmail check is already running.")
        try:
            connection = self._connection(path)
            if not connection:
                raise GmailError("Connect Gmail first.")
            now = datetime.now(timezone.utc)
            previous = self._results.get(path)
            since = now - timedelta(days=HISTORY_DAYS)
            if not backfill and previous and not previous["error"] and not previous.get("skipped"):
                since = datetime.fromisoformat(previous["at"]) - RECEIPT_BEFORE_SAVE
            result = {"at": now.isoformat(), "checked": 0, "confirmed": 0, "ambiguous": 0,
                      "unmatched": 0, "skipped": 0, "error": None}
            try:
                self._check_mail(path, connection, result, since)
            except GmailError as exc:
                result["error"] = str(exc)
            except (OSError, sqlite3.Error):
                logger.warning("Gmail check could not read or update the local workspace")
                result["error"] = "Could not update the local application tracker. Try again."
            self._results[path] = result
            return result
        finally:
            lock.release()

    def _check_mail(self, path: Path, connection: dict, result: dict, since: datetime) -> None:
        with closing(database.connect(path)) as db, httpx.Client(timeout=12, trust_env=False) as client:
            oldest = db.execute(
                "SELECT MIN(created_at) FROM applications WHERE status IN "
                "('preparing', 'ready_for_review', 'submission_attempted', 'submission_uncertain')"
            ).fetchone()[0]
            if oldest is None:
                return
            since = max(since, datetime.fromisoformat(oldest).astimezone(timezone.utc) - RECEIPT_BEFORE_SAVE)
            token = _request(client, "POST", TOKEN_URL, data={
                **self._client().credentials(), "refresh_token": connection["refresh_token"],
                "grant_type": "refresh_token",
            })
            if not token.get("access_token"):
                raise GmailError("Google did not issue a Gmail access token. Reconnect Gmail.")
            headers = {"Authorization": f"Bearer {token['access_token']}"}
            params = {"q": f"after:{int(since.timestamp())} {_SUBJECT_QUERY}", "maxResults": 100}
            seen_pages = set()
            while True:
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
                    try:
                        message = _request(client, "GET", f"{GMAIL}/messages/{message_id}", headers=headers,
                                           params={"format": "full"})
                    except GmailMessageUnavailable:
                        result["skipped"] += 1
                        continue
                    result["checked"] += 1
                    confirmation = Confirmation.from_message(message_id, message)
                    if confirmation:
                        outcome = confirmation.record(db, connection["email"])
                        if outcome in {"confirmed", "ambiguous", "unmatched"}:
                            result[outcome] += 1
                token = page.get("nextPageToken")
                if not token:
                    break
                if token in seen_pages:
                    raise GmailError("Gmail returned an incomplete search. Try Check Gmail now again.")
                seen_pages.add(token)
                params["pageToken"] = token
            if result["skipped"] and not result["checked"]:
                raise GmailError("Gmail could not open any unprocessed search results. Try again or reconnect.")

    async def run(self) -> None:
        while True:
            paths = (self.db_path.parent / "users").glob("*/job_agent.db") if self.accounts else (self.db_path,)
            for path in paths:
                if not self._connection_file(path).is_file():
                    continue
                try:
                    await asyncio.to_thread(self.check, path, backfill=False)
                except GmailError:
                    continue  # manual check already running, or disconnected
                except Exception:
                    logger.warning("Unexpected Gmail check failure")
            await asyncio.sleep(POLL_SECONDS)
