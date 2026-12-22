"""Job-specific technical evidence suggestions. Prompts enter the bank's review queue, never its evidence pool."""

import re
import sqlite3

from app import bank, core_skills, evidence, technical_requirements
from app.resume_duplicates import printed_bullets, repeats_point, same_accomplishment
from app.vocabulary import find_terms

_EXAMPLE = {
    "Test automation": "automate a regression scenario and verify the expected behavior",
    "API testing": "check an endpoint's response and error behavior",
    "Data validation": "check a transformation or reconcile source and target data",
    "Kubernetes and deployment": "verify workload readiness or diagnose a deployment issue",
    "CI/CD": "run a build or regression stage and investigate failures",
    "Languages": "implement a specific test, utility, or service change",
}

# Skills with no category above: a concrete draft to adapt, so the prompt says what kind of work would count.
# {label} is the posting's own spelling; every draft names the skill, so an edited draft still shows it.
_DRAFTS = {
    "incident response": "Handled {label} for [system]: triaged [alert or report], found the root cause in "
                         "[component], and restored service in [time]",
    "compliance": "Produced {label} evidence for [regulation or standard] on [system], such as [audit records, "
                  "access controls, or test results]",
    "devsecops": "Added {label} checks ([dependency, image, or secret] scanning) to the [CI/CD tool] pipeline for "
                 "[system], which caught [issue]",
    "ai agents": "Built or tested {label} in [system or project] that call [tools or APIs] to [task], and checked "
                 "[behavior or result]",
    "distributed systems": "Tested or debugged {label} in [system]: [queues, retries, replication, or failover], "
                           "and found [result]",
    "observability": "Added {label} to [system] with [metrics, logs, or traces in which tool], which found [problem]",
    "microservices": "Built, tested, or debugged {label} in [system] that call each other through [APIs or "
                     "messaging], and [result]",
    "security testing": "Ran {label} on [system] with [tool or method], found [issue], and verified the fix",
    "performance testing": "Ran {label} on [system] with [tool] at [load], found [bottleneck], and [result]",
    "model evaluation": "Performed {label} for [model or project] using [evaluation tool or dataset] to check "
                        "[quality criteria] and identify [failure pattern]",
    "model serving": "Implemented or validated {label} through [runtime or API], checking [latency, errors, or rollout]",
    "model training": "Ran {label} for [model] using [framework and dataset] and measured [evaluation result]",
    "production ml systems": "Operated or tested {label} in [production environment], using [tools] to check "
                             "[deployment, reliability, or performance]",
    "data pipelines": "Built or validated {label} from [source] to [destination], checking [transformation or data quality]",
    "data engineering": "Applied {label} on [system] by [building or testing a data workflow] and verifying [actual result]",
    "monitoring": "Used {label} in [system] to track [logs, metrics, or alerts] with [tool] and diagnose [issue]",
    "alerting": "Validated {label} in [monitoring tool] by triggering [failure] and checking [threshold or notification]",
    "datadog": "Used {label} to [monitor, troubleshoot, or configure what] in [system], verifying [signal or outcome]",
    "salesforce": "Tested or integrated {label} with [system or API], verifying [record mapping, workflow, or error handling]",
    "sap": "Validated a {label} integration with [system or interface], checking [data mapping, reconciliation, or failure handling]",
    "power bi": "Built or validated {label} reports for [workflow], reconciling [metrics] against [data source]",
    "rag": "Built or evaluated {label} for [use case], retrieving [source material] and checking [how the model grounded its answers]",
    "gds": "Tested or integrated {label} in [travel system] with [provider], validating [booking or ticketing behavior]",
    "ndc": "Tested or integrated {label} in [travel system] with [provider], validating [offer, order, or servicing behavior]",
}


# Which jobs have had their gaps worked out, and by which version of the review. A job saved before gap review
# existed (or reviewed by an older version) is reviewed again the first time it is opened (ensure); it takes under
# a second. Raise REVIEW_VERSION when the rules or the prompts change.
REVIEW_VERSION = 15
_RUNS = """CREATE TABLE IF NOT EXISTS gap_review_runs (
    job_id INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE, synced_at TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1, source_key TEXT NOT NULL DEFAULT '')"""


def _runs_table(conn: sqlite3.Connection) -> None:
    conn.execute(_RUNS)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(gap_review_runs)")}
    if "version" not in columns:
        conn.execute("ALTER TABLE gap_review_runs ADD COLUMN version INTEGER NOT NULL DEFAULT 1")
    if "source_key" not in columns:
        conn.execute("ALTER TABLE gap_review_runs ADD COLUMN source_key TEXT NOT NULL DEFAULT ''")


def _latest_resume(conn, job_id: int):
    return conn.execute("""SELECT d.id, d.content FROM documents d JOIN applications a ON a.id=d.application_id
                           WHERE a.job_id=? AND d.kind IN ('resume', 'freelance_resume')
                           ORDER BY d.kind='resume' DESC, d.version DESC LIMIT 1""", (job_id,)).fetchone()


def _source_key(updated_at, resume) -> str:
    return f"{updated_at}:{resume['id'] if resume else ''}"


def ensure(conn: sqlite3.Connection, job) -> bool:
    """Work out this job's technical gaps if that was never done with the current review. True if it ran."""
    _runs_table(conn)
    profile = conn.execute("SELECT updated_at FROM profile WHERE id=1").fetchone()
    if not profile:
        return False
    source = _source_key(profile["updated_at"], _latest_resume(conn, job.id))
    if conn.execute("SELECT 1 FROM gap_review_runs WHERE job_id=? AND version>=? AND source_key=?",
                    (job.id, REVIEW_VERSION, source)).fetchone():
        return False
    sync(conn, job)
    conn.commit()
    return True


def _key(skill: str) -> str:
    return technical_requirements.key(skill)


def _label(skill: str, job, requirement: str = "", heading: bool = True) -> str:
    """The skill as the posting spells it ("DevSecOps", "AI agents"), not the lowercase matching form. As a heading
    a lowercase term starts with a capital ("Incident response"); inside a sentence it stays as written."""
    shown = core_skills.display(skill)
    if shown != shown.lower():
        return shown
    for name in [*job.required_skills, *job.preferred_skills]:
        if _key(name) == _key(skill) and name != name.lower():
            return name
    m = re.search(rf"\b{re.escape(shown)}\b", f"{requirement}\n{job.description or ''}", re.IGNORECASE)
    if m and m.group(0) != m.group(0).lower():
        return m.group(0)
    return shown[:1].upper() + shown[1:] if heading else shown


def _example(skill: str, label: str) -> str:
    """A draft to adapt, only if it is true: concrete enough to show what kind of work would count."""
    category = core_skills.category_of(skill)
    if _key(skill) in _DRAFTS:
        body = _DRAFTS[_key(skill)].format(label=label)
    elif category in _EXAMPLE:
        body = (f"Used {label} to {_EXAMPLE[category]} for [system or project], checked [specific behavior or data], "
                "and observed [actual result]")
    else:
        body = f"Used {label} to [build, test, or fix what] in [system or project], and [the result you saw]"
    return f"Draft only if true: {body}."


def _parts(name: str) -> list[str]:
    """A combined skill from the posting's list, checked part by part: "Docker/GitHub Actions/Azure" is three
    skills, and "version control (Git)" is Git. A known term with a slash ("CI/CD") stays whole."""
    if any(_key(term) == _key(name) for _, _, term in find_terms(name)):
        return [name]
    if m := re.fullmatch(r"\s*(.+?)\s*\((.+)\)\s*", name):
        return _parts(m.group(2)) if _is_technical(m.group(2)) else _parts(m.group(1))
    parts = [x.strip() for x in name.split("/") if x.strip()]
    if len(parts) > 1 and all(len(x) > 2 for x in parts):
        return [x for part in parts for x in _parts(part)]
    return [name]


def _is_technical(skill: str) -> bool:
    return bool(technical_requirements.options(skill))


def sync(conn: sqlite3.Connection, job) -> None:
    from app import repository
    from app.errors import NotFoundError
    try:
        profile = repository.get_profile(conn)
    except NotFoundError:
        return
    latest = _latest_resume(conn, job.id)
    uncovered = None
    if latest:
        from app import resume_match, tailoring
        from pydantic import ValidationError
        try:
            resume = tailoring.TailoredResume.model_validate_json(latest["content"])
        except ValidationError:
            pass
        else:
            coverage = resume_match.analyze(resume, profile, job)
            uncovered = {r.keyword for r in coverage.rows if r.needs_bank_evidence}
    records = {row.id: row for row in bank.verified(profile)}
    by_category = {}
    owners_with_text = [(r.owner, r.text) for r in records.values()]
    owners_with_text += [(owner.company, text) for owner in profile.experience for text in owner.highlights]
    owners_with_text += [(owner.name, text) for owner in profile.projects for text in owner.highlights]
    for owner, text in owners_with_text:
        for _, _, term in find_terms(text):
            if category := core_skills.category_of(term):
                by_category.setdefault(category, owner)
    pending = {}
    if profile.experience or profile.projects:
        for item in technical_requirements.for_job(job):
            if _saved_skill(records.values(), item.options):
                continue
            if uncovered is not None:
                if item.label not in uncovered:
                    continue
            elif technical_requirements.profile_evidence(profile, item.options):
                continue
            for skill in item.options:
                pending.setdefault(skill, item.source)
    for skill, requirement in pending.items():
        label = _label(skill, job, requirement)
        owner = by_category.get(core_skills.category_of(skill))
        example = _example(skill, _label(skill, job, requirement, heading=False))
        conn.execute(
            """INSERT INTO gap_suggestions (job_id, skill, requirement, owner_hint, example)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(job_id, skill) DO UPDATE SET skill=excluded.skill,
                 requirement=excluded.requirement, owner_hint=excluded.owner_hint, example=excluded.example""",
            (job.id, label, requirement, owner, example),
        )
    for row in conn.execute("SELECT id, skill FROM gap_suggestions WHERE job_id=? AND state='pending'", (job.id,)):
        if _key(row["skill"]) not in pending:
            conn.execute("DELETE FROM gap_suggestions WHERE id=?", (row["id"],))
    from datetime import datetime, timezone
    _runs_table(conn)
    raw_profile = conn.execute("SELECT updated_at FROM profile WHERE id=1").fetchone()
    conn.execute("""INSERT OR REPLACE INTO gap_review_runs (job_id, synced_at, version, source_key)
                    VALUES (?, ?, ?, ?)""",
                 (job.id, datetime.now(timezone.utc).isoformat(), REVIEW_VERSION,
                  _source_key(raw_profile["updated_at"], latest)))


def list_suggestions(conn, job_id: int | None = None) -> list[dict]:
    from app import repository

    _columns(conn)
    sql = """SELECT s.*, j.title AS job_title, j.company AS job_company FROM gap_suggestions s
             JOIN jobs j ON j.id=s.job_id WHERE s.state='pending'"""
    where = " AND s.job_id=?" if job_id is not None else ""
    rows = [dict(row) for row in conn.execute(sql + where + " ORDER BY s.id DESC", () if job_id is None else (job_id,))]
    if not rows:
        return rows
    records = bank.verified(repository.get_profile(conn))
    rows = [row for row in rows if not _saved_skill(records, technical_requirements.options(row["skill"]))]
    used_by_job: dict[int, list[str]] = {}
    for row in reversed(rows):
        used = used_by_job.setdefault(row["job_id"], _resume_work(conn, row["job_id"]))
        terms = requirement_for(repository.get_job(conn, row["job_id"]), row["skill"])[0]
        if _usable_draft(row, terms, records, used):
            used.append(row["draft_text"])
        else:
            row.update(draft_text=None, draft_owner=None, draft_note=None, draft_basis=None, draft_is_related=0)
    return rows


def verified_options(conn, job_id: int) -> list[dict]:
    """Verified bullets available for the first or next résumé."""
    from app import repository, resume_match, tailoring
    from app.errors import NotFoundError
    from pydantic import ValidationError

    job = repository.get_job(conn, job_id)
    try:
        profile = repository.get_profile(conn)
    except NotFoundError:
        return []
    latest = _latest_resume(conn, job_id)
    resume = None
    if latest is not None:
        try:
            resume = tailoring.TailoredResume.model_validate_json(latest["content"])
        except ValidationError:
            pass

    used = list(printed_bullets(resume)) if resume else []
    if resume:
        coverage = resume_match.analyze(resume, profile, job)
        choices = ((row.keyword, row.options) for row in coverage.rows if row.placement == "verified")
    else:
        records = [r for r in bank.verified(profile) if not r.caveat]
        owners = {e.company for e in profile.experience} | {p.name for p in profile.projects}
        choices = ((skill.label, [resume_match.EvidenceOption(record_id=r.id, owner=r.owner, text=r.text)
                                  for r in records if r.owner in owners
                                  and technical_requirements.supports(r.text, skill.options)])
                   for skill in technical_requirements.for_job(job))
    suggestions = []
    for keyword, options in choices:
        options = [option for option in options if not _repeats_draft(option.text, used)]
        if options:
            suggestions.append({"keyword": keyword, "options": options[:3]})
            used.append(options[0].text)
    return suggestions


def approved_record_ids(conn, job_id: int) -> tuple[str, ...]:
    rows = conn.execute("""SELECT record_id FROM gap_suggestions WHERE job_id=? AND state='approved'
                           AND record_id IS NOT NULL ORDER BY id DESC""", (job_id,))
    ids = [row["record_id"] for row in rows]
    ids.extend(row["record_id"] for row in conn.execute(
        "SELECT record_id FROM job_resume_evidence WHERE job_id=? ORDER BY rowid DESC", (job_id,)))
    return tuple(dict.fromkeys(ids))


def confirm(conn, suggestion_id: int, owner_name: str, text: str, in_transaction: bool = False,
            *, refresh: bool = True) -> tuple[str, int]:
    """Add one confirmed line to the bank and pin it to its job. refresh: also ask for a new resume now.
    in_transaction: part of confirm_many, which opens and commits one transaction for all of them."""
    from app import repository
    from app.errors import ConflictError, NotFoundError
    from app.schemas import ApplicationCreate, BankRecord, Profile

    if not in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM gap_suggestions WHERE id=?", (suggestion_id,)).fetchone()
        if not row:
            raise NotFoundError("That technical gap is no longer on your review list.")
        app_row = conn.execute("SELECT id FROM applications WHERE job_id=?", (row["job_id"],)).fetchone()
        if row["state"] == "approved" and app_row:
            in_transaction or conn.commit()
            return row["record_id"], app_row["id"]
        if row["state"] != "pending":
            raise ConflictError("That technical gap has already been dismissed.")
        skill = row["skill"]
        if text == row["example"] or bank.is_review_draft(text) or bank.has_unfilled_details(text):
            raise ConflictError("Confirm a complete bullet that describes your own work.")
        terms, _ = requirement_for(repository.get_job(conn, row["job_id"]), skill)
        if not technical_requirements.supports(text, terms):
            raise ConflictError(f"Mention {skill} or a recognized equivalent in the bullet and describe what you did with it.")
        profile = Profile.model_validate(repository.get_profile(conn).model_dump(exclude={"updated_at"}))
        owners = {x.company.casefold(): (x.company, "experience") for x in profile.experience}
        owners.update({x.name.casefold(): (x.name, "project") for x in profile.projects})
        if owner_name.casefold() not in owners:
            raise ConflictError("Choose an employer or project from your saved profile.")
        owner, kind = owners[owner_name.casefold()]
        records = profile.experience_bank
        existing = next((r for r in records if r.owner == owner and r.text.casefold() == text.casefold()), None)
        if existing and existing.status == "not_true":
            raise ConflictError("That statement was previously marked not true. Enter the corrected experience.")
        verified = bank.verified(profile)
        saved = _saved_skill(verified, terms, preferred_owner=owner)
        if saved:
            existing = saved
        else:
            matching, conflict = _confirmation_overlap(verified, owner, text, terms)
            if conflict:
                raise ConflictError(conflict)
            existing = matching or existing
        staged = next((r for r in records if r.id == row["record_id"] and r.owner == owner
                       and r.status == "unverified" and bank.is_review_draft(r.text)), None)
        note = "Confirmed from technical gap review"
        if existing or staged:
            existing = existing or staged
            rid = existing.id
            if existing.status != "verified":
                records = [r.model_copy(update={"text": text, "status": "verified", "status_note": note, "added_for_resume": True})
                           if r.id == rid else r for r in records]
        else:
            used = {r.id for r in records}
            rid = next((f"GAP{n:02d}" for n in range(1, 1000) if f"GAP{n:02d}" not in used), None)
            if rid is None:
                raise ConflictError("The experience bank has no free IDs for additional technical gap records.")
            records = [*records, BankRecord(id=rid, text=text, owner=owner, owner_kind=kind,
                                           group=skill, status="verified", status_note=note, added_for_resume=True)]
        if records is not profile.experience_bank:
            repository.save_profile(conn, profile.model_copy(update={"experience_bank": records}), commit=False)
        aid = app_row["id"] if app_row else repository.create_application(
            conn, ApplicationCreate(job_id=row["job_id"]), commit=False).id
        conn.execute("UPDATE gap_suggestions SET state='approved', record_id=? WHERE id=?", (rid, suggestion_id))
        if refresh:
            conn.execute("INSERT OR IGNORE INTO resume_refresh_requests (application_id) VALUES (?)", (aid,))
        in_transaction or conn.commit()
        return rid, aid
    except Exception:
        if not in_transaction:
            conn.rollback()
        raise


def confirm_many(conn, items: list[tuple[int, str, str]], allow_partial: bool = False, report_errors: bool = False,
                 job_id: int | None = None, verified_ids: tuple[str, ...] = (),
                 ) -> tuple[list[str], list[int], dict[int, str]]:
    """Save reviewed lines together and schedule one refresh per job. Interactive callers can keep valid lines."""
    from app import repository
    from app.errors import ConflictError, NotFoundError
    from app.schemas import ApplicationCreate

    collect_errors = allow_partial or report_errors
    conn.execute("BEGIN IMMEDIATE")
    try:
        records, apps = [], []
        rejected = {}
        if verified_ids:
            if job_id is None:
                raise ConflictError("Choose the job for these verified bullets.")
            available = {option.record_id for row in verified_options(conn, job_id) for option in row["options"]}
            pinned = {row["record_id"] for row in conn.execute(
                "SELECT record_id FROM job_resume_evidence WHERE job_id=?", (job_id,))}
            if set(verified_ids) - available - pinned:
                raise ConflictError("One of the verified examples has changed. Reload the job's review list.")
        for suggestion_id, owner_name, text in items:
            row = conn.execute("SELECT skill, job_id FROM gap_suggestions WHERE id=?", (suggestion_id,)).fetchone()
            skill = row["skill"] if row else "this skill"
            if collect_errors:
                conn.execute("SAVEPOINT review_line")
            try:
                if job_id is not None and (row is None or row["job_id"] != job_id):
                    raise ConflictError("This suggestion no longer belongs to the job's review list.")
                rid, aid = confirm(conn, suggestion_id, owner_name, text, in_transaction=True)
            except (ConflictError, NotFoundError) as exc:
                if not collect_errors:
                    if isinstance(exc, ConflictError):
                        raise ConflictError(f"{skill}: {exc}") from exc
                    raise
                conn.execute("ROLLBACK TO review_line")
                conn.execute("RELEASE review_line")
                rejected[suggestion_id] = str(exc)
                continue
            if collect_errors:
                conn.execute("RELEASE review_line")
            records.append(rid)
            if aid not in apps:
                apps.append(aid)
        if rejected and not allow_partial:
            conn.rollback()
            return [], [], rejected
        if verified_ids:
            new_ids = list(dict.fromkeys(rid for rid in verified_ids if rid not in pinned))
            conn.executemany("INSERT INTO job_resume_evidence (job_id, record_id) VALUES (?, ?)",
                             [(job_id, rid) for rid in new_ids])
            if new_ids:
                application = conn.execute("SELECT id FROM applications WHERE job_id=?", (job_id,)).fetchone()
                aid = application["id"] if application else repository.create_application(
                    conn, ApplicationCreate(job_id=job_id), commit=False).id
                conn.execute("INSERT OR IGNORE INTO resume_refresh_requests (application_id) VALUES (?)", (aid,))
                if aid not in apps:
                    apps.append(aid)
            records.extend(rid for rid in verified_ids if rid not in records)
        conn.commit()
        return records, apps, rejected
    except Exception:
        conn.rollback()
        raise


# ---------------------------------------------------------------------------------------------------------------
# Suggest a bullet: the AI proposes where and how you would have used the skill. It is only a suggestion, kept with the
# gap and never in the bank, until you add it yourself.

_DRAFT_SYSTEM = """You suggest ONE resume bullet for a skill that a job posting asks for and that a candidate's records
do not show yet. The candidate reads the suggestion and adds it only if they really did that work, so propose the most
believable version: the employer and the task where someone in that role would most likely have used the skill.

How to choose:
1. Pick the employer or project where the skill fits best: the same kind of system, neighbouring tools, the right
   period. Prefer employers over personal projects, and the most recent employer when two fit equally well.
2. Take a real system or workflow from its records and describe a separate task inside it where the skill belongs. Do
   not repeat a record with the tool swapped.

Rules for the bullet:
- Name the skill exactly as it is given, once. If it lists alternatives ("A or B"), name the one that fits best.
- One sentence, past tense, no first person, 16-28 words. Start with a specific verb such as Traced, Configured,
  Automated, Validated or Reconciled. Never "Used", "Leveraged" or "Worked with".
- The skill is the only new thing. Every other product or tool you name must be in that employer's records.
- No numbers, percentages, team sizes, awards or results, and no leadership claims (led, managed, mentored, owned).
- It must read as finished: no placeholders, questions, hedges or "if confirmed".
- owner must be exactly one of the listed names. based_on lists the record IDs of the workflow it builds on.
- why: one short sentence telling the candidate why it fits there.

Style example: 'Traced checkout discrepancies through the nightly reconciliation workflow, comparing Airflow task logs
with source records to isolate failures in the import step.'"""

_DRAFT_SCHEMA = {
    "type": "object",
    "properties": {
        "owner": {"type": "string"},
        "text": {"type": "string"},
        "based_on": {"type": "array", "items": {"type": "string"}},
        "why": {"type": "string"},
    },
    "required": ["owner", "text", "based_on", "why"],
}


def _columns(conn: sqlite3.Connection) -> None:
    have = {row[1] for row in conn.execute("PRAGMA table_info(gap_suggestions)")}
    for column in ("draft_owner", "draft_text", "draft_note", "draft_is_related", "draft_basis"):
        if column not in have:
            kind = "INTEGER NOT NULL DEFAULT 0" if column == "draft_is_related" else "TEXT"
            conn.execute(f"ALTER TABLE gap_suggestions ADD COLUMN {column} {kind}")


_REPEATED_DRAFT = "This work is already on the résumé or another suggestion. Describe a different accomplishment."


def _saved_skill(records, terms, *, preferred_owner=None):
    matches = [record for record in records if technical_requirements.supports(record.text, terms)]
    return next((r for r in matches if r.owner == preferred_owner), matches[0] if matches else None)


def _confirmation_overlap(records, owner, text, terms):
    similar = [record for record in records if same_accomplishment(text, record.text)]
    eligible = [r for r in similar if r.owner == owner and technical_requirements.supports(r.text, terms)]
    matching = next((r for r in eligible if r.text == text.strip()), eligible[0] if eligible else None)
    if matching:
        return matching, None
    if any(r.owner != owner for r in similar):
        return None, "Similar work is saved under another employer or project. Describe what was distinct here."
    if similar:
        return None, "This repeats a saved bullet. Describe the distinct work you did with this skill."
    return None, None


def _resume_work(conn, job_id: int) -> list[str]:
    from pydantic import ValidationError
    from app.resume_render import _sentences
    from app.tailoring import TailoredResume

    latest = _latest_resume(conn, job_id)
    if latest is None:
        return []
    try:
        resume = TailoredResume.model_validate_json(latest["content"])
    except ValidationError:
        return []
    originals = [bullet.original for role in resume.experience for bullet in role.bullets]
    return [*printed_bullets(resume), *_sentences(resume.summary), *originals]


def _other_drafts(conn, row) -> list[str]:
    return [peer["draft_text"] for peer in conn.execute(
        """SELECT draft_text FROM gap_suggestions WHERE job_id=? AND id!=? AND state='pending'
           AND draft_text IS NOT NULL AND draft_is_related=0""", (row["job_id"], row["id"]))]


def _repeats_draft(text: str, existing: list[str]) -> bool:
    return any(same_accomplishment(text, other) for other in existing)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9+#.]+", evidence.normalize(text.casefold())) if len(w) > 2}


def _candidates(profile, job, row, owner: str | None = None) -> list[dict]:
    """Your employers and projects, most relevant to this skill first, each with its closest records."""
    focus = _words(f"{row['skill']} {row['requirement']} {job.title}")
    skill_words = _words(row["skill"])
    terms = technical_requirements.options(row["skill"])
    category = core_skills.category_of(row["skill"])
    owners: dict[str, dict] = {}
    for e in profile.experience:
        owners.setdefault(e.company, {"name": e.company, "kind": "experience", "role": e.title,
                                      "dates": f"{e.start_date} to {e.end_date or 'present'}", "lines": [],
                                      "skills": list(e.skills)})
        lines = owners[e.company]["lines"]
        lines.extend((f"PROFILE_{i}", h) for i, h in enumerate(e.highlights, len(lines) + 1))
    for p in profile.projects:
        owners.setdefault(p.name, {"name": p.name, "kind": "project", "role": "personal project", "dates": "",
                                   "lines": [("PROFILE_1", p.description)], "skills": list(p.skills)})
        lines = owners[p.name]["lines"]
        lines.extend((f"PROFILE_{i}", h) for i, h in enumerate(p.highlights, len(lines) + 1))
    for r in bank.verified(profile):
        if r.owner in owners and not r.caveat:
            owners[r.owner]["lines"].append((r.id, r.text))
    ranked = []
    for o in owners.values():
        if owner and o["name"].casefold() != owner.strip().casefold():
            continue
        def score(line):
            words = _words(line)
            same_area = category and any(core_skills.category_of(t) == category for _, _, t in find_terms(line))
            direct = technical_requirements.supports(line, terms)
            related = technical_requirements.related_strength(line, terms)
            return 30 * direct + 5 * related + 3 * len(words & skill_words) + len(words & focus) + (3 if same_area else 0)
        lines = sorted({t: (rid, t) for rid, t in o["lines"]}.values(), key=lambda x: -score(x[1]))
        o["known"] = "\n".join([*(text for _, text in lines), *o["skills"]])
        o["lines"] = lines[:6]
        o["score"] = sum(score(t) for _, t in lines[:3]) + (5 if o["name"] == row["owner_hint"] else 0)
        ranked.append(o)
    ranked.sort(key=lambda o: -o["score"])
    return ranked[:4]


_GENERIC_OPENER = re.compile(
    r"^(?:(?:I|We)\b|(?:used|utilized|leveraged|employed|applied|worked with|"
    r"gained experience with|had experience with|was responsible for)\b)", re.IGNORECASE)


def requirement_for(job, skill: str) -> tuple[tuple[str, ...], str | None]:
    """What meets this gap: any option of the posting's requirement ("Docker or Podman"), and its label."""
    key = _key(skill)
    for item in technical_requirements.for_job(job):
        if key in item.options:
            return item.options, item.label if len(item.options) > 1 else None
    return technical_requirements.options(skill), None


def _draft_problems(text: str, terms: tuple[str, ...], label: str, known: str) -> tuple[list[str], list[str]]:
    """What makes a suggestion unusable, and what would only make it better."""
    from app import ats, claims

    must, should = [], []
    if not technical_requirements.supports(text, terms):
        must.append(f"It must name {label}, written exactly like that.")
    without_skill = text
    for name in sorted({label, *(ats.skill_terms(label)), *terms}, key=len, reverse=True):
        without_skill = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", "", without_skill, flags=re.IGNORECASE)
    if claims._NUMBER.search(without_skill) or claims.NUMBER_WORDS.search(without_skill):
        must.append("It must not contain numbers or amounts.")
    if claims.LEADERSHIP.search(text):
        must.append("It must not claim leadership (led, managed, mentored).")
    if bank.has_unfilled_details(text) or bank.is_review_draft(text):
        must.append("It must be a finished sentence with no placeholders.")
    invented = [name for _, _, name in find_terms(without_skill)
                if ats.is_named_tool(name) and _key(name) not in terms
                and not technical_requirements.mentions(known, (_key(name),))]
    if invented:
        must.append(f"Remove {', '.join(dict.fromkeys(invented))}: that employer's records don't mention it.")
    if _GENERIC_OPENER.match(text):
        should.append("Start with the specific action, not with 'Used' or 'Worked with'.")
    if re.search(r"[.!?]\s+[A-Z]", text.rstrip(".")):
        should.append("Write one sentence.")
    if not 12 <= len(text.split()) <= 32:
        should.append(f"It must be 16-28 words (it has {len(text.split())}).")
    return must, should


def draft(conn: sqlite3.Connection, llm, suggestion_id: int, again: bool = False, owner: str | None = None) -> dict:
    """The AI's suggested bullet for this gap (written once and kept; again=True writes a different one)."""
    from app import metrics, repository
    from app.errors import ConflictError, NotFoundError
    from app.llm import LLMOutputError

    _columns(conn)
    row = conn.execute("SELECT * FROM gap_suggestions WHERE id=? AND state='pending'", (suggestion_id,)).fetchone()
    if not row:
        raise NotFoundError("That technical gap is no longer on your review list.")
    job = repository.get_job(conn, row["job_id"])
    profile = repository.get_profile(conn)
    terms, alternatives = requirement_for(job, row["skill"])
    verified = bank.verified(profile)
    if _saved_skill(verified, terms):
        sync(conn, job)
        conn.commit()
        return {"id": row["id"], "already_covered": True}
    existing = _resume_work(conn, row["job_id"]) + _other_drafts(conn, row)
    if (not again and (not owner or owner.casefold() == (row["draft_owner"] or "").casefold())
            and _usable_draft(row, terms, verified, existing)):
        return dict(row)
    candidates = _candidates(profile, job, row, owner)
    if not candidates:
        raise ConflictError("Choose an employer or project from your saved profile." if owner
                            else "Add an employer or project to your profile first.")
    label = alternatives or _label(_key(row["skill"]), job, row["requirement"], heading=False)

    blocks = []
    for o in candidates:
        lines = "\n".join(f"  - [{rid}] {text}" for rid, text in o["lines"])
        blocks.append(f"{o['name']} ({o['kind']}; {o['role']}{'; ' + o['dates'] if o['dates'] else ''}):\n{lines}")
    prompt = (f"JOB: {job.title} at {job.company}\nTHE POSTING ASKS FOR: {row['requirement']}\nSKILL: {label}\n\n"
              "WHERE THE CANDIDATE WORKED (best fit first), with what their records say they did:\n\n"
              + "\n\n".join(blocks))
    if again and row["draft_text"]:
        prompt += f"\n\nTHE CANDIDATE DID NOT WANT THIS ONE, so suggest a different task: {row['draft_text']}"
        existing.append(row["draft_text"])
    by_name = {o["name"].casefold(): o for o in candidates}
    note, best = "", None
    for _ in range(3):
        try:
            answer = metrics.call(llm, "technical gap draft", _DRAFT_SYSTEM, prompt + note, _DRAFT_SCHEMA)
        except LLMOutputError:
            continue
        text = " ".join(str(answer.get("text") or "").split())
        # with one employer to choose from, its name needs no guessing
        place = by_name.get(str(answer.get("owner") or "").casefold().strip()) or (candidates[0] if owner else None)
        must, should = _draft_problems(text, terms, label, place["known"] if place else "")
        if not place:
            must.append("owner must be exactly one of the listed names.")
        elif conflict := _confirmation_overlap(verified, place["name"], text, terms)[1]:
            must.append(conflict)
        elif any(r.owner == place["name"] and repeats_point(text, r.text) for r in verified):
            should.append("It is very close to a saved record. Describe a different task in that workflow.")
        if _repeats_draft(text, existing):
            must.append(_REPEATED_DRAFT)
        if not must and (best is None or len(should) < best[0]):
            sources = dict(place["lines"])
            basis = next((sources[rid] for rid in map(str, answer.get("based_on") or []) if rid in sources), None)
            best = len(should), place["name"], text, " ".join(str(answer.get("why") or "").split())[:300], basis
        if not must and not should:
            break
        note = f"\n\nYOUR LAST ANSWER: {text}\nFIX: {' '.join(must + should)}"
    if best is None:
        raise LLMOutputError(f"The AI couldn't write a usable {label} bullet this time. Try again, or write your own.")
    _, name, text, why, basis = best
    with conn:
        changed = conn.execute(
            """UPDATE gap_suggestions SET draft_owner=?, draft_text=?, draft_note=?, draft_is_related=0, draft_basis=?
               WHERE id=? AND state='pending'""", (name, text, why or None, basis, row["id"])).rowcount
    if not changed:
        raise ConflictError("This skill has already been reviewed. Refresh the list.")
    return dict(conn.execute("SELECT * FROM gap_suggestions WHERE id=?", (row["id"],)).fetchone())


def _usable_draft(row, terms, verified, existing) -> bool:
    """A kept suggestion still names the skill and repeats nothing saved or printed since it was written."""
    text = row["draft_text"]
    return bool(text and not row["draft_is_related"] and not bank.has_unfilled_details(text)
                and technical_requirements.supports(text, terms) and not _repeats_draft(text, existing)
                and not _confirmation_overlap(verified, row["draft_owner"], text, terms)[1])
