"""One application's match with its posting: the score, what goes on the résumé by itself, and what is still a gap.

Before the first résumé the score is what your verified records and skills support; after that it is measured on the
latest résumé. Everything here is computed from saved data: no AI call.
"""

import sqlite3

from pydantic import BaseModel, ValidationError

from app import bank, gap_review, repository, resume_match, technical_requirements
from app.freelance import RESUME_KINDS
from app.resume_match import ON_RESUME, Coverage
from app.tailoring import TailoredResume


class Tool(BaseModel):
    keyword: str
    required: bool
    owner: str | None = None
    text: str | None = None


class Gap(BaseModel):
    keyword: str
    required: bool
    source: str = ""
    suggestion_id: int
    skill: str                        # the option the suggestion is about ("Docker" of "Docker or Podman")
    option_ids: list[int]             # every option's suggestion: "not my experience" covers them all
    dismissed: bool = False
    listed_only: bool = False         # in your skills list, but no bullet shows it
    owner: str | None = None
    text: str | None = None
    note: str | None = None


class MatchView(BaseModel):
    job_id: int
    score: float | None               # None: the posting lists no technical skills to compare
    after_update: float | None        # the score a new résumé can reach with what is already backed
    resume_version: int | None = None
    added: list[Tool]                 # on the résumé, or going on it when it is created
    waiting: list[Tool]               # backed by your records but not on the latest résumé yet
    gaps: list[Gap]


def _score(coverage: Coverage, placements: set[str]) -> float | None:
    total = sum(2 if row.required else 1 for row in coverage.rows)
    hit = sum(2 if row.required else 1 for row in coverage.rows if row.placement in placements)
    return round(100 * hit / total, 1) if total else None


def build(conn: sqlite3.Connection, application_id: int) -> MatchView:
    job = repository.get_job(conn, repository.get_application(conn, application_id).job_id)
    profile = repository.get_profile(conn)
    gap_review.ensure(conn, job)
    docs = repository.list_documents(conn, application_id)
    latest = next((d for kind in RESUME_KINDS for d in docs if d.kind == kind), None)    # the freelance one if it is the only one
    try:
        resume = TailoredResume.model_validate_json(latest.content) if latest else None
    except ValidationError:
        resume, latest = None, None
    profile = bank.complete(profile)
    coverage = resume_match.analyze(resume or resume_match.empty_resume(profile), profile, job)
    backed = {"verified"} if resume else {"verified", "profile"}     # a listed skill is printed on the first résumé
    now = ON_RESUME if resume else backed

    def tools(placements: set[str]) -> list[Tool]:
        return [Tool(keyword=row.keyword, required=row.required,
                     owner=row.options[0].owner if row.options else row.owner,
                     text=row.options[0].text if row.options else row.evidence)
                for row in coverage.rows if row.placement in placements]

    drafts = {row["id"]: row for row in gap_review.list_suggestions(conn, job.id)}
    saved: dict[str, sqlite3.Row] = {}
    for row in conn.execute("SELECT id, skill, state FROM gap_suggestions WHERE job_id=? AND state!='approved'", (job.id,)):
        saved[technical_requirements.key(row["skill"])] = row
    records = [r.text for r in profile.experience_bank if r.status == "verified"]
    gaps = []
    for row in coverage.rows:
        if row.placement in now | backed:
            continue
        options = [saved[t] for t in technical_requirements.options(row.keyword) if t in saved]
        if not options:
            continue
        pending = [o for o in options if o["state"] == "pending"]
        # of several alternatives, the one closest to what you have done
        best = max(pending or options, key=lambda o: max(
            (technical_requirements.related_strength(t, (technical_requirements.key(o["skill"]),)) for t in records),
            default=0))
        draft = drafts.get(best["id"], {})
        gaps.append(Gap(keyword=row.keyword, required=row.required, source=row.source, suggestion_id=best["id"],
                        skill=best["skill"], option_ids=[o["id"] for o in options], dismissed=not pending,
                        listed_only=row.placement == "profile", owner=draft.get("draft_owner"),
                        text=draft.get("draft_text"), note=draft.get("draft_note")))
    return MatchView(job_id=job.id, score=_score(coverage, now), after_update=_score(coverage, now | backed),
                     resume_version=latest.version if latest else None, added=tools(now),
                     waiting=tools(backed) if resume else [], gaps=gaps)
