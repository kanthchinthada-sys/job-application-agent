"""Job-specific technical evidence suggestions. Prompts enter the bank's review queue, never its evidence pool."""

import re
import sqlite3

from app import bank, core_skills, evidence, technical_requirements
from app.resume_duplicates import printed_bullets, same_accomplishment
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
                           WHERE a.job_id=? AND d.kind='resume' ORDER BY d.version DESC LIMIT 1""", (job_id,)).fetchone()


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
    profile = repository.get_profile(conn)
    records = bank.verified(profile)
    rows = [row for row in rows if not _saved_skill(records, technical_requirements.options(row["skill"]))]
    review_records = [r for r in profile.experience_bank if r.status == "unverified" and bank.is_review_draft(r.text)]
    reviews = {r.id: r.text for r in review_records}
    # Earlier drafts can still be checked in a browser after their replacement has been saved.
    pending_skills = {_key(row["skill"]) for row in rows}
    retired = {}
    for record in review_records:
        skill = _key(record.group or "")
        if (skill in pending_skills
                and _confirmation_overlap(records, record.owner, record.text, technical_requirements.options(record.group))[1]):
            retired.setdefault(skill, []).append(record.text)
    used_by_job = {}
    for row in reversed(rows):
        jid = row["job_id"]
        superseded = list(retired.get(_key(row["skill"]), []))
        if superseded:
            row["superseded_texts"] = superseded
        if not row["draft_text"]:
            continue
        if jid not in used_by_job:
            used_by_job[jid] = _resume_work(conn, jid)
        used = used_by_job[jid]
        draft = [text for text in (row["draft_text"], row["draft_basis"]) if text]
        proposal = reviews.get(row["record_id"])
        terms = technical_requirements.options(row["skill"])
        candidate = proposal or (row["draft_text"] if not row["draft_is_related"] else None)
        unsafe = candidate and _confirmation_overlap(records, row["draft_owner"], candidate, terms)[1]
        reused = row["draft_reused_id"]
        if unsafe or (not reused and any(_repeats_draft(text, used) for text in draft)):
            row["superseded_texts"] = list(dict.fromkeys([*superseded, row["draft_text"], *([proposal] if proposal else [])]))
            row.update(draft_text=None, draft_owner=None, draft_note=None, draft_basis=None, draft_is_related=0,
                       draft_reused_id=None)
            proposal = None
        elif proposal and _repeats_draft(proposal, used):
            row["superseded_texts"] = list(dict.fromkeys([*superseded, proposal]))
            proposal = None
        used.extend(text for text in (row["draft_text"], row["draft_basis"], proposal) if text)
        row["review_text"] = proposal
        if proposal is None:
            row["record_id"] = None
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
            *, use_related: bool = False) -> tuple[str, int]:
    """Add one confirmed line to the bank and ask for a new resume for its job. in_transaction: part of
    confirm_many, which opens and commits one transaction for all of them."""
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
        if row["state"] == "approved" and app_row and not use_related:
            in_transaction or conn.commit()
            return row["record_id"], app_row["id"]
        if row["state"] != "pending":
            raise ConflictError("That technical gap has already been dismissed.")
        skill = row["skill"]
        if text == row["example"] or bank.is_review_draft(text) or bank.has_unfilled_details(text):
            raise ConflictError("Confirm a complete bullet that describes your own work.")
        if use_related:
            _check_related_acceptance(conn, row, owner_name, text)
        elif not technical_requirements.supports(text, technical_requirements.options(skill)):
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
        terms = technical_requirements.options(skill)
        saved = _saved_skill(verified, terms, preferred_owner=owner) if not use_related else None
        if saved:
            existing = saved
        else:
            matching, conflict = _confirmation_overlap(verified, owner, text, terms, related=use_related)
            if conflict:
                raise ConflictError(conflict)
            existing = matching or existing
        staged = None if use_related else next((r for r in records if r.id == row["record_id"] and r.owner == owner
                                               and r.status == "unverified" and bank.is_review_draft(r.text)), None)
        note = "Confirmed related experience" if use_related else "Confirmed from technical gap review"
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
                                           group=None if use_related else skill, status="verified", status_note=note, added_for_resume=True)]
        if records is not profile.experience_bank:
            repository.save_profile(conn, profile.model_copy(update={"experience_bank": records}), commit=False)
        aid = app_row["id"] if app_row else repository.create_application(
            conn, ApplicationCreate(job_id=row["job_id"]), commit=False).id
        if use_related:
            changed = conn.execute("INSERT OR IGNORE INTO job_resume_evidence (job_id, record_id) VALUES (?, ?)",
                                   (row["job_id"], rid)).rowcount
        else:
            conn.execute("UPDATE gap_suggestions SET state='approved', record_id=? WHERE id=?", (rid, suggestion_id))
            changed = True
        if changed:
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
# Draft a new way of expressing documented work and ask the candidate to confirm it before saving it to the bank.

_BULLET_STYLE = """Lead with the documented contribution and name the workflow, system, or artifact it affected.
Work the target skill into that same action as the method, component, or surface tested. Put it where an engineer
would naturally mention it. Keep one or two concrete details from the source. Combine records only when they describe
the same piece of work. Keep the outcome or purpose only if the source supports it. Use an accurate action verb
such as Validated, Traced, Configured, or Reconciled. Avoid 'Used X to', 'Leveraged X', 'worked with X', a list of
tools, a keyword appended as an aside, and wording lifted from the posting. Build around one concrete action and a
short supporting detail. Cut redundant closers such as 'within that workflow' and never refer to the source notes,
documentation of the example, or the job posting. Omit the employer name when it is already the role heading.
Style example only: 'Traced checkout discrepancies through the nightly reconciliation workflow, comparing
Airflow task logs with source records to isolate failures in the import step.'"""

_DRAFT_SYSTEM = """You help a job seeker add one line to their experience bank for a skill a job posting asks for.
Write ONE resume bullet describing work documented at a single listed employer or project. You may name a capability
the records demonstrate even if they use different words. Preserve the scope of the work and the tools actually used.
Rules:
- Set related=false when the source directly demonstrates the skill. Name it once in that case.
- One sentence, past tense, starts with a strong action verb, 16-28 words, no first person.
- No numbers, percentages, team sizes, awards, certifications, or leadership claims (led, managed, mentored, owned).
- Use the posting only to identify the skill. Do not infer use of a specific product or protocol from related work,
  move work between employers and personal projects, or describe evaluation or testing as building or training models.
- Prefer documented employment evidence, starting with the most recent matching employer, before project evidence.
- If a saved résumé or experience-bank record shows a genuinely transferable activity, set related=true and
  write the bullet using only documented work. Leave out the requested skill name and cite the record's ID.
  Look for experience that serves the same purpose as the requested tool, such as validating model predictions
  or comparing evaluation results when the request names a machine-learning library.
- For a related result, review_bullet is a separate conditional example beginning 'If confirmed:' with the requested
  skill. When the skill could fit the documented activity, write a finished example for the candidate to confirm.
  Keep the same employer and workflow. Add no unsupported named services, metrics or results.
- If no record supports either direct or related work, pick the listed employer or project whose role best fits.
  Set related=false and based_on=[]. Write a complete hypothetical bullet in text showing how the requested
  skill could be used in that type of role. It will be labelled unverified for private review. Name no invented
  system, customer, result or accomplishment beyond the hypothetical task itself. Never leave text or owner empty.
- Each bullet must describe distinct work. If a previous draft covered the same activity, choose different evidence.
  Changing the tool, employer, or wording alone does not make a second accomplishment.
- Never output placeholders, questions, or instructions to edit.
- owner must be exactly one of the listed names; based_on lists the record IDs the bullet builds on.
- why: one short sentence saying why this employer or project fits.

""" + _BULLET_STYLE

_DRAFT_SCHEMA = {
    "type": "object",
    "properties": {
        "owner": {"type": "string"},
        "text": {"type": "string"},
        "based_on": {"type": "array", "items": {"type": "string"}},
        "related": {"type": "boolean"},
        "review_bullet": {"type": "string"},
        "why": {"type": "string"},
    },
    "required": ["owner", "text", "based_on", "why", "related", "review_bullet"],
}


def _columns(conn: sqlite3.Connection) -> None:
    have = {row[1] for row in conn.execute("PRAGMA table_info(gap_suggestions)")}
    for column in ("draft_owner", "draft_text", "draft_note", "draft_is_related", "draft_basis", "draft_reused_id"):
        if column not in have:
            kind = "INTEGER NOT NULL DEFAULT 0" if column == "draft_is_related" else "TEXT"
            conn.execute(f"ALTER TABLE gap_suggestions ADD COLUMN {column} {kind}")


_REPEATED_DRAFT = "This work is already on the résumé or another suggestion. Describe a different accomplishment."


def _saved_skill(records, terms, *, preferred_owner=None):
    matches = [record for record in records if technical_requirements.supports(record.text, terms)]
    return next((r for r in matches if r.owner == preferred_owner), matches[0] if matches else None)


def _confirmation_overlap(records, owner, text, terms, *, related=False):
    similar = [record for record in records if same_accomplishment(text, record.text)]
    eligible = [r for r in similar if r.owner == owner and (related or technical_requirements.supports(r.text, terms))]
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
    peers = conn.execute("""SELECT draft_text, draft_basis FROM gap_suggestions
                            WHERE job_id=? AND id!=? AND state='pending' AND draft_text IS NOT NULL""",
                         (row["job_id"], row["id"]))
    return [text for peer in peers for text in (peer["draft_text"], peer["draft_basis"]) if text]


def _other_reviews(conn, row, records) -> list[str]:
    linked = {r["record_id"] for r in conn.execute(
        "SELECT record_id FROM gap_suggestions WHERE job_id=? AND id!=? AND state='pending'",
        (row["job_id"], row["id"]))}
    return [r.text for r in records if r.id in linked and r.id != row["record_id"]
            and r.status == "unverified" and bank.is_review_draft(r.text)]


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
                                      "dates": f"{e.start_date} to {e.end_date or 'present'}", "lines": []})
        lines = owners[e.company]["lines"]
        lines.extend((f"PROFILE_{i}", h) for i, h in enumerate(e.highlights, len(lines) + 1))
    for p in profile.projects:
        owners.setdefault(p.name, {"name": p.name, "kind": "project", "role": "personal project", "dates": "",
                                   "lines": [("PROFILE_1", p.description)]})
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
        o["lines"] = lines[:6]
        o["score"] = sum(score(t) for _, t in lines[:3]) + (5 if o["name"] == row["owner_hint"] else 0)
        ranked.append(o)
    ranked.sort(key=lambda o: -o["score"])
    return ranked[:4]


_GENERIC_OPENER = re.compile(
    r"^(?:(?:I|We)\b|(?:used|utilized|leveraged|employed|applied|worked with|"
    r"gained experience with|had experience with|was responsible for)\b)", re.IGNORECASE)
_OPENER_FEEDBACK = "Lead with the contribution to a specific system or workflow and weave the skill into that work."
_DRAFT_NARRATION = re.compile(r"\b(?:(?:according to|as noted in) (?:the )?(?:saved |source )?(?:notes|records)|"
                              r"(?:in|within) (?:that|this) (?:\w+ )?workflow)\b", re.I)
_REVIEW_HEDGE = re.compile(r"\b(?:as a possible|possibly|potentially|if applicable|where applicable)\b", re.I)


def _draft_problems(text: str, skill: str, label: str) -> list[str]:
    from app import claims
    problems = []
    if not technical_requirements.supports(text, technical_requirements.options(skill)):
        problems.append(f"It must name {label}.")
    without_skill = re.sub(rf"(?<!\w){re.escape(label)}(?!\w)", "", text, flags=re.IGNORECASE)
    if claims._NUMBER.search(without_skill) or claims.NUMBER_WORDS.search(without_skill):
        problems.append("It must not contain numbers or amounts.")
    if claims.LEADERSHIP.search(text):
        problems.append("It must not claim leadership (led, managed, mentored).")
    if bank.has_unfilled_details(text):
        problems.append("It must be a finished sentence with no placeholders.")
    if _GENERIC_OPENER.match(text):
        problems.append(_OPENER_FEEDBACK)
    if _DRAFT_NARRATION.search(text):
        problems.append("Cut references to the source and redundant phrases such as 'within that workflow'.")
    if re.search(r"[.!?]\s+[A-Z]", text.rstrip(".")):
        problems.append("Write one sentence.")
    if not 12 <= len(text.split()) <= 30:
        problems.append(f"It must be 16-28 words (it has {len(text.split())}).")
    return problems


def _names_target(text, terms):
    from app import ats
    return technical_requirements.mentions(text, terms) or any(ats.keyword_in(text, term) for term in terms)


def _store_draft(conn, row, owner, text, note, related=False, basis=None, reuse_id=None, practice_example=False):
    from app.errors import ConflictError

    with conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = _resume_work(conn, row["job_id"]) + _other_drafts(conn, row)
        if not (reuse_id or practice_example) and (_repeats_draft(text, existing) or (basis and _repeats_draft(basis, existing))):
            raise ConflictError(_REPEATED_DRAFT)
        changed = conn.execute(
            """UPDATE gap_suggestions SET draft_owner=?, draft_text=?, draft_note=?, draft_is_related=?, draft_basis=?,
               draft_reused_id=?, record_id=CASE WHEN ? IS NULL AND draft_owner=? THEN record_id ELSE NULL END
               WHERE id=? AND state='pending'""",
            (owner, text, note, int(related), basis, reuse_id, reuse_id, owner, row["id"]),
        ).rowcount
        if not changed:
            raise ConflictError("This skill has already been reviewed. Refresh the list.")
    return dict(conn.execute("SELECT * FROM gap_suggestions WHERE id=?", (row["id"],)).fetchone())


_REVIEW_SYSTEM = """Write one conditional résumé bullet for a skill the applicant might have used, for private review.
Start with 'If confirmed:' and follow it with a complete 16-28 word bullet naming the requested skill once. Base it
on the first documented activity. Preserve its scope and specify where the proposed skill could fit in that workflow.
Keep the existing tools in their documented roles. Do not substitute the new tool for a documented one or invent
additional services, metrics, results, or responsibilities. Preserve platform boundaries: prior Kubernetes checks
do not establish that serverless work ran in those namespaces, and prior use of one AI platform does not establish
how a different model was hosted or accessed. Give the proposed skill a distinct technical role in the same
workflow. Preserve what was checked without inferring a root cause or resolution. If the skill has no plausible
role, return empty text. Put any uncertainty in the 'If confirmed:' label. Write the bullet without hedges or
placeholders.

""" + _BULLET_STYLE


def _review_problems(text, skill, source, profile, job):
    from app import ats, claims
    from app.tailoring import check_rewording

    if not bank.is_review_draft(text):
        return ["Start the proposal with 'If confirmed:'."]
    bullet = text.split(":", 1)[1].strip()
    problems = _draft_problems(bullet, skill, skill)
    if _REVIEW_HEDGE.search(bullet):
        problems.append("Put any uncertainty in the 'If confirmed:' label and keep the bullet specific.")
    # The requested skill is the only hypothetical addition. Every other claim is checked against the saved work.
    allowed_terms = f"{source}\n{skill}"
    if reason := check_rewording(allowed_terms, bullet, job, max_growth=None):
        problems.append(reason)
    problems.extend(p["detail"] for p in claims.check(bullet, [source], profile, job,
                                                      everything=allowed_terms, posting_words=False))
    terms = technical_requirements.options(skill)
    if not _names_target(source, terms):
        targets = {*terms, _key(skill)}
        tools = [(start, end, _key(name)) for start, end, name in find_terms(bullet) if ats.is_named_tool(name)]
        for (_, end, left), (start, _, right) in zip(tools, tools[1:]):
            if ({left, right} & targets and re.fullmatch(
                r"\s+(?:through|via|on|(?:hosted|served|running|deployed|backed) (?:by|on))\s+",
                bullet[end:start], re.IGNORECASE
            )):
                problems.append("Do not imply the new tool runs through another named platform. Describe its own role.")
    return list(dict.fromkeys(problems))



def _illustrative_bullet(skill: str) -> str:
    """A complete example for private review when the model cannot supply a usable draft."""
    examples = {
        "prototyping": "Built a reconciliation prototype to convert mapping rules into executable checks and gave reviewers a way to inspect exceptions.",
        "soapui": "Built SoapUI test cases for SOAP requests, checking response schemas and asserting the expected faults for invalid payloads.",
        "swagger": "Reviewed endpoint definitions in Swagger, comparing documented request parameters and response codes with the API's behavior during integration testing.",
        "webdriverio": "Automated browser regression scenarios with WebdriverIO, checking session expiry and whether users could resume interrupted flows after signing back in.",
        "salesforce": "Validated Salesforce case routing by checking assignment rules, permission boundaries, and failed record updates across test accounts.",
        "sap": "Reconciled purchase order data exchanged with SAP, tracing mapping differences and duplicate document identifiers through the integration.",
        "power bi": "Verified Power BI measures against source totals and tested how report filters affected the numbers displayed to users.",
        "pytorch": "Checked PyTorch inference on batches of different sizes, inspecting prediction shapes and masking behavior on padded inputs.",
        "scikit-learn": "Compared Scikit-Learn model predictions across cross-validation folds, reviewing classification errors for patterns across the held-out samples.",
        "tensorflow": "Validated TensorFlow model exports by comparing predictions before and after serialization on a representative set of inputs.",
        "mlflow": "Reviewed MLflow experiment runs to trace changes in evaluation results back to their parameter and dataset versions.",
        "evaluation frameworks": "Designed test cases for evaluation frameworks that distinguish unsupported answers from failures to retrieve the right context.",
        "model evaluation": "Compared expected and generated outputs during model evaluation, inspecting misclassified examples for patterns tied to input quality.",
    }
    if example := examples.get(_key(skill)):
        return example
    category = core_skills.category_of(skill)
    if category == "Test automation":
        return (f"Expanded regression coverage with {skill}, checking expected and failure behavior "
                "and recording discrepancies for investigation before release.")
    if category == "API testing":
        return (f"Validated API behavior with {skill}, checking request and response contracts "
                "and documenting failures for investigation before release.")
    if category == "Data validation" or _key(skill) in {"sap", "salesforce", "power bi"}:
        return (f"Validated data flows with {skill}, reconciling source and output records "
                "and documenting discrepancies for follow-up.")
    if category in {"Kubernetes and deployment", "CI/CD", "Cloud and messaging"}:
        return (f"Validated a release workflow with {skill}, checking readiness and failure behavior "
                "and recording issues for follow-up before rollout.")
    if _key(skill) in {"datadog", "observability", "alerting", "monitoring"}:
        return (f"Verified operational signals with {skill}, checking whether failure scenarios "
                "produced the expected metrics and alerts for investigation.")
    return (f"Completed a technical validation exercise with {skill}, checking expected behavior against "
            "requirements and documenting issues that needed follow-up.")


def _fallback_examples(skill: str) -> tuple[str, ...]:
    """Distinct activities to review when the first example would repeat an existing line."""
    return (
        _illustrative_bullet(skill),
        f"Reproduced intermittent failures with {skill} under controlled inputs, isolating the conditions that triggered "
        "each failure and recording steps the team could rerun.",
        f"Evaluated the behavior of {skill} against a known baseline, comparing how configuration changes affected "
        "the outputs and documenting which differences warranted further investigation.",
    )


def stage_review(conn, suggestion_id, llm, proposal=None, *, rewrite=False):
    """Save a separate unverified bank draft. Confirmation still goes through the job's evidence form."""
    from app import metrics, repository
    from app.errors import ConflictError, NotFoundError
    from app.llm import LLMOutputError
    from app.schemas import BankRecord, Profile

    _columns(conn)
    row = conn.execute("SELECT * FROM gap_suggestions WHERE id=? AND state='pending'", (suggestion_id,)).fetchone()
    if row is None:
        raise NotFoundError("That skill is no longer on your review list.")
    if not row["draft_text"] or not row["draft_owner"]:
        raise ConflictError("Write a bullet before saving a review draft.")
    skill, owner = row["skill"], row["draft_owner"]
    profile = repository.get_profile(conn)
    existing = next((r for r in profile.experience_bank if r.id == row["record_id"]
                     and r.status == "unverified" and bank.is_review_draft(r.text)), None)
    duplicates = _resume_work(conn, row["job_id"]) + _other_drafts(conn, row)
    terms = technical_requirements.options(skill)
    verified = bank.verified(profile)
    if existing and not rewrite and not _repeats_draft(existing.text, duplicates) and not _confirmation_overlap(
            verified, owner, existing.text, terms)[1]:
        return existing
    source = row["draft_text"]
    job = repository.get_job(conn, row["job_id"])
    if proposal is None and not row["draft_is_related"]:
        proposal = bank.REVIEW_PREFIX + source
    elif proposal is None:
        schema = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}
        prompt = f"Requested skill: {skill}\nDocumented work at {owner}: {source}"
        feedback = ""
        for _ in range(2):
            answer = metrics.call(llm, "conditional experience bank review", _REVIEW_SYSTEM, prompt + feedback, schema)
            proposal = " ".join(str(answer.get("text") or "").split())
            problems = _review_problems(proposal, skill, source, profile, job)
            if conflict := _confirmation_overlap(verified, owner, proposal, terms)[1]:
                problems.append(conflict)
            if not problems:
                break
            feedback = "\nRevise the proposal: " + " ".join(problems)
    text = " ".join(str(proposal or "").split())
    example = text.removeprefix(bank.REVIEW_PREFIX)
    # A practice example is a separate hypothetical, so it is checked against its own stated scope.
    basis = example if example in _fallback_examples(skill) else source
    if (len(text) > 600 or _repeats_draft(text, duplicates)
            or _confirmation_overlap(verified, owner, text, terms)[1]
            or _review_problems(text, skill, basis, profile, job)):
        raise LLMOutputError("The AI did not return a usable conditional review bullet.")

    conn.execute("BEGIN IMMEDIATE")
    try:
        current = conn.execute("SELECT state, draft_owner, draft_text, record_id FROM gap_suggestions WHERE id=?",
                               (suggestion_id,)).fetchone()
        if (not current or current["state"] != "pending" or current["draft_owner"] != owner
                or current["draft_text"] != source):
            raise ConflictError("The suggestion changed. Refresh it before saving a review draft.")
        profile = Profile.model_validate(repository.get_profile(conn).model_dump(exclude={"updated_at"}))
        records = profile.experience_bank
        owners = {x.company: "experience" for x in profile.experience}
        owners.update({x.name: "project" for x in profile.projects})
        if owner not in owners:
            raise ConflictError("The suggested employer or project is no longer in your profile.")
        eligible = [r for r in records if r.owner == owner and r.status == "unverified" and bank.is_review_draft(r.text)]
        linked = next((r for r in eligible if r.id == current["record_id"]), None)
        other_reviews = _other_reviews(conn, row, records)
        if (_repeats_draft(text, other_reviews + _resume_work(conn, row["job_id"]))
                or _confirmation_overlap(bank.verified(profile), owner, text, terms)[1]):
            raise LLMOutputError(_REPEATED_DRAFT)
        note = f"Unverified {skill} proposal from job review."
        if row["draft_is_related"]:
            note += f" Related evidence: {source}"
        existing = next((r for r in eligible if r.group and _key(r.group) == _key(skill) and r.text == text), None)
        if not rewrite and linked and linked.text == text:
            existing = linked
        elif linked and not conn.execute(
            "SELECT 1 FROM gap_suggestions WHERE record_id=? AND id!=?", (linked.id, suggestion_id)
        ).fetchone():
            existing = linked.model_copy(update={"text": text, "status_note": note})
            repository.save_profile(conn, profile.model_copy(update={"experience_bank": [
                existing if r.id == linked.id else r for r in records
            ]}), commit=False)
        if existing is None:
            used = {r.id for r in records}
            rid = next((f"REV{n:02d}" for n in range(1, 1000) if f"REV{n:02d}" not in used), None)
            if rid is None:
                raise ConflictError("The experience bank has no free IDs for additional review drafts.")
            existing = BankRecord(id=rid, owner=owner, owner_kind=owners[owner], group=skill, text=text,
                                  status="unverified", status_note=note, added_for_resume=True)
            repository.save_profile(conn, profile.model_copy(update={"experience_bank": [*records, existing]}), commit=False)
        conn.execute("UPDATE gap_suggestions SET record_id=? WHERE id=?", (existing.id, suggestion_id))
        conn.commit()
        return existing
    except Exception:
        conn.rollback()
        raise


def _stage_generated_review(conn, llm, draft, proposal, *, rewrite=False):
    from app.llm import LLMOutputError

    if proposal:
        try:
            record = stage_review(conn, draft["id"], llm, proposal, rewrite=rewrite)
        except LLMOutputError:
            return draft
        return {**draft, "record_id": record.id, "review_text": record.text}
    return draft


def _related_problems(text, support, profile, job, terms):
    from app import resume_writer
    problems = resume_writer._bullet_problems(text, support, profile, job, [])
    if len(text.split()) < 8 or bank.has_unfilled_details(text) or _names_target(text, terms):
        problems.append("Use a finished bullet without placeholders or the target skill name.")
    return problems


def _check_related_acceptance(conn, row, owner, text):
    from app import repository
    from app.errors import ConflictError

    if not row["draft_is_related"] or row["draft_owner"] != owner or row["draft_text"] != text:
        raise ConflictError("The suggestion changed. Reload and review the current related bullet.")
    profile = repository.get_profile(conn)
    if reused := row["draft_reused_id"]:
        if not any(r.id == reused and r.owner == owner and r.text == text for r in bank.verified(profile)):
            raise ConflictError("The saved bullet changed. Refresh the suggestion to pick up the current version.")
        return
    job = repository.get_job(conn, row["job_id"])
    sources = [line for candidate in _candidates(profile, job, row, owner) for _, line in candidate["lines"]]
    terms = technical_requirements.options(row["skill"])
    if (not sources or _names_target(text, terms)
            or (text not in sources and _related_problems(text, sources, profile, job, terms))):
        raise ConflictError("This related bullet no longer matches your saved work. Generate a fresh suggestion.")


def _related_draft(conn, llm, row, job, profile, candidates, label, terms, existing, *, rewrite=False) -> dict | None:
    """Write a usable bullet for adjacent work while keeping the named tool open as a gap."""
    from app import metrics
    from app.llm import LLMOutputError, LLMUnavailableError

    latest = profile.experience[0].company if profile.experience else None
    reviewed = {r.id for r in bank.verified(profile) if r.status_note == "Confirmed from technical gap review"}
    sources = []
    for candidate in candidates:
        employer = (2 if candidate["name"] == latest else 1) if candidate["kind"] == "experience" else 0
        for record_id, text in candidate["lines"]:
            if (len(text) > 600 or bank.has_unfilled_details(text) or _names_target(text, terms)
                    or _repeats_draft(text, existing)):
                continue
            if strength := technical_requirements.related_strength(text, terms):
                sources.append((employer, record_id not in reviewed, strength,
                                not record_id.startswith("PROFILE_"), candidate["name"], text))
    if not sources:
        return None
    sources.sort(key=lambda item: item[:4], reverse=True)
    _, _, _, _, owner, original = sources[0]
    support = [text for _, _, _, _, name, text in sources if name == owner][:3]
    prompt = (f"Target requirement: {label}\nEmployer or project: {owner}\nSaved work, most relevant first:\n- "
              + "\n- ".join(support))
    schema = {"type": "object", "properties": {"text": {"type": "string"}, "review_bullet": {"type": "string"}},
              "required": ["text", "review_bullet"]}
    system = ("Write one complete, concise résumé bullet in past tense from the first saved record. Briefly "
              "rewrite it for clarity, retaining the specific workflow, main action, tools and scope. "
              "Use other records only for context when they describe the same work. "
              "In text, never name the target skill, imply its use, or add tools or claims. No placeholders. "
              "In review_bullet, follow these separate instructions:\n" + _REVIEW_SYSTEM)
    verified = bank.verified(profile)
    text, retry, proposal = original, "", ""
    for _ in range(2):
        try:
            result = metrics.call(llm, "related technical experience bullet", system, prompt + retry, schema)
        except (LLMOutputError, LLMUnavailableError):
            break
        proposed = " ".join(str(result.get("text") or "").split())
        problems = _related_problems(proposed, support, profile, job, terms)
        if _repeats_draft(proposed, existing):
            problems.append(_REPEATED_DRAFT)
        if not problems:
            text = proposed
            candidate = " ".join(str(result.get("review_bullet") or "").split())
            if not candidate:
                break
            else:
                problems = _review_problems(candidate, row["skill"], text, profile, job)
            if conflict := _confirmation_overlap(verified, owner, candidate, terms)[1]:
                problems.append(conflict)
            if not problems and _repeats_draft(candidate, existing):
                problems = [_REPEATED_DRAFT]
            if not problems:
                proposal = candidate
                break
        retry = "\nUse the first saved line closely. Fix these issues: " + "; ".join(problems)
    note = f"{'AI-written bullet' if text != original else 'Saved bullet'} for related work. " \
           f"Direct experience with {label} remains unverified."
    saved = _store_draft(conn, row, owner, text, note, related=True, basis=original)
    if not proposal:
        proposal = bank.REVIEW_PREFIX + _illustrative_bullet(row["skill"])
    return _stage_generated_review(conn, llm, saved, proposal, rewrite=rewrite)


def draft(conn: sqlite3.Connection, llm, suggestion_id: int, again: bool = False, owner: str | None = None) -> dict:
    """The AI's line for this gap (written once and kept; again=True writes a new one)."""
    from app import metrics, repository
    from app.errors import ConflictError, NotFoundError
    from app.llm import LLMOutputError, LLMUnavailableError
    _columns(conn)
    row = conn.execute("SELECT * FROM gap_suggestions WHERE id=? AND state='pending'", (suggestion_id,)).fetchone()
    if not row:
        raise NotFoundError("That technical gap is no longer on your review list.")
    job = repository.get_job(conn, row["job_id"])
    profile = repository.get_profile(conn)
    terms = technical_requirements.options(row["skill"])
    verified = bank.verified(profile)
    if _saved_skill(verified, terms):
        sync(conn, job)
        conn.commit()
        return {"id": row["id"], "already_covered": True}
    existing = _resume_work(conn, row["job_id"]) + _other_drafts(conn, row)
    review = next((r.text for r in profile.experience_bank if r.id == row["record_id"] and bank.is_review_draft(r.text)), "")
    candidate = review or (row["draft_text"] if not row["draft_is_related"] else None)
    earlier = [text for text in (row["draft_text"], row["draft_basis"]) if text]
    if (row["draft_text"] and not bank.has_unfilled_details(row["draft_text"]) and not again
            and (not owner or owner.casefold() == (row["draft_owner"] or "").casefold())
            and (row["draft_reused_id"] or not any(_repeats_draft(text, existing) for text in earlier))
            and not (candidate and _confirmation_overlap(verified, row["draft_owner"], candidate, terms)[1])):
        return {**dict(row), "review_text": review or None}
    other_reviews = _other_reviews(conn, row, profile.experience_bank)
    existing += other_reviews
    candidates = _candidates(profile, job, row, owner)
    if not candidates:
        if owner:
            raise ConflictError("Choose an employer or project from your saved profile.")
        raise LLMOutputError("Add an employer or project to your profile first.")
    label = _label(_key(row["skill"]), job, row["requirement"], heading=False)    # as the posting writes it
    direct = any(technical_requirements.supports(text, terms) for o in candidates for _, text in o["lines"])
    if not direct:
        if related := _related_draft(conn, llm, row, job, profile, candidates, label, terms, existing, rewrite=again):
            return related

    blocks = []
    for o in candidates:
        lines = "\n".join(f"  - {f'[{rid}] ' if rid else ''}{text}" for rid, text in o["lines"])
        blocks.append(f"{o['name']} ({o['kind']}; {o['role']}{'; ' + o['dates'] if o['dates'] else ''}):\n{lines}")
    prompt = (f"JOB: {job.title} at {job.company}\nTHE POSTING ASKS FOR: {row['requirement']}\nSKILL: {label}\n\n"
              "WHERE THE CANDIDATE WORKED (most relevant first), with what their records say they did:\n\n"
              + "\n\n".join(blocks))
    names = {o["name"].casefold(): o["name"] for o in candidates}
    records = {o["name"]: {rid: text for rid, text in o["lines"] if rid} for o in candidates}
    note = ""
    for _ in range(2):
        try:
            answer = metrics.call(llm, "technical gap draft", _DRAFT_SYSTEM, prompt + note, _DRAFT_SCHEMA)
        except (LLMOutputError, LLMUnavailableError):
            break
        text = " ".join(str(answer.get("text") or "").split()).strip()
        drafted_owner = names.get(str(answer.get("owner") or "").casefold().strip())
        if not text and not drafted_owner:
            note = ("\n\nFIX: Return a complete hypothetical bullet for private review, with the exact skill "
                    "and the best fitting employer or project from the list.")
            continue
        why = " ".join(str(answer.get("why") or "").split())[:300]
        related = answer.get("related") is True
        evidence = records.get(drafted_owner, {})
        ids = [str(rid) for rid in answer.get("based_on") or []]
        basis = evidence.get(ids[0]) if ids else None
        if related:
            if not ids or any(rid not in evidence for rid in ids):
                problems = ["Cite numbered evidence from the same employer or project."]
            else:
                problems = _related_problems(text, [evidence[rid] for rid in ids], profile, job, terms)
        else:
            problems = _draft_problems(text, row["skill"], label)
            if conflict := _confirmation_overlap(verified, drafted_owner, text, terms)[1]:
                problems.append(conflict)
        if not drafted_owner:
            problems.append("Choose the employer or project whose records support the bullet.")
        if _repeats_draft(text, existing) or (basis and _repeats_draft(basis, existing)):
            problems.append(_REPEATED_DRAFT)
        proposal = " ".join(str(answer.get("review_bullet") or "").split()) if related else bank.REVIEW_PREFIX + text
        if related and (not proposal or _repeats_draft(proposal, existing)
                        or _confirmation_overlap(verified, drafted_owner, proposal, terms)[1]
                        or _review_problems(proposal, row["skill"], text, profile, job)):
            proposal = bank.REVIEW_PREFIX + _illustrative_bullet(row["skill"])
        if not problems:
            if related:
                why = f"Direct experience with {label} remains unverified. {why}".strip()
            saved = _store_draft(conn, row, drafted_owner, text, why or None, related=related, basis=basis)
            return _stage_generated_review(conn, llm, saved, proposal, rewrite=again)
        note = f"\n\nYOUR LAST ANSWER: {text}\nFIX: {' '.join(problems)}"
    best = next((item for item in candidates if item["kind"] == "experience"), candidates[0])
    for text in _fallback_examples(row["skill"]):
        if _repeats_draft(text, existing) or _confirmation_overlap(verified, best["name"], text, terms)[1]:
            continue
        saved = _store_draft(conn, row, best["name"], text, "Example for review. Confirm only if you did this work.")
        return _stage_generated_review(conn, llm, saved, bank.REVIEW_PREFIX + text, rewrite=again)

    # Reuse the strongest saved accomplishment once when available space, or another suggestion,
    # already covers the work. The selected record is pinned by ID; no duplicate is added to the bank.
    candidates_by_owner = {item["name"]: item for item in candidates}
    related_records = [(r, technical_requirements.related_strength(r.text, terms)) for r in verified
                       if r.owner in candidates_by_owner and not r.caveat and not _names_target(r.text, terms)]
    suitable = [(r, strength) for r, strength in related_records if strength]
    if suitable:
        record, _ = max(suitable, key=lambda item: (
            item[1], not _repeats_draft(item[0].text, existing), item[0].owner_kind == "experience",
            candidates_by_owner[item[0].owner]["score"]))
        note = f"Saved work that can support this application. Direct experience with {label} remains unverified."
        return _store_draft(conn, row, record.owner, record.text, note, related=True, reuse_id=record.id)

    # A brand-new profile can still review a complete practice example. It remains conditional until confirmed.
    text = _illustrative_bullet(row["skill"])
    saved = _store_draft(conn, row, best["name"], text, "Practice example for review. Confirm only if you did this work.",
                         practice_example=True)
    return {**saved, "review_text": bank.REVIEW_PREFIX + text}
