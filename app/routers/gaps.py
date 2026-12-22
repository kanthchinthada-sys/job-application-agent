"""Review suggested technical evidence and regenerate the associated job's resume on confirmation."""

import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field, StringConstraints

from app import gap_review
from app.dependencies import get_connection, preparer
from app.errors import NotFoundError
from app.schemas import StrictModel

router = APIRouter(tags=["experience bank"])
Conn = Annotated[sqlite3.Connection, Depends(get_connection)]


class ConfirmGap(StrictModel):
    owner: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=600)]
    confirmed: Literal[True]
    generate: bool = True      # false: only save it; you create the résumé when you're done with the gaps


@router.get("/experience-gaps")
def list_gaps(conn: Conn, job_id: int | None = None):
    from app import repository

    if job_id is not None:
        gap_review.ensure(conn, repository.get_job(conn, job_id))
    else:
        for row in conn.execute("SELECT job_id FROM applications WHERE status IN ('preparing', 'ready_for_review')").fetchall():
            gap_review.ensure(conn, repository.get_job(conn, row["job_id"]))
    return gap_review.list_suggestions(conn, job_id)


@router.get("/experience-gaps/verified")
def list_verified_examples(job_id: int, conn: Conn):
    return gap_review.verified_options(conn, job_id)


@router.post("/experience-gaps/{suggestion_id}/draft")
def draft_gap(suggestion_id: int, request: Request, conn: Conn, again: bool = False, owner: str | None = None):
    """Suggest a bullet for a gap. It stays a suggestion, outside the bank, until you confirm it."""
    from app.dependencies import llm as account_llm
    return gap_review.draft(conn, account_llm(request), suggestion_id, again, owner=owner)


@router.post("/experience-gaps/{suggestion_id}/confirm")
def confirm_gap(suggestion_id: int, body: ConfirmGap, request: Request, conn: Conn):
    record_id, application_id = gap_review.confirm(conn, suggestion_id, body.owner, body.text, refresh=body.generate)
    return {"record_id": record_id, "application_id": application_id,
            "preparation": preparer(request).refresh_resume(application_id) if body.generate else None}


class ConfirmItem(StrictModel):
    id: int
    owner: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=600)]


class ConfirmGaps(StrictModel):
    items: Annotated[list[ConfirmItem], Field(max_length=200)]
    confirmed: Literal[True]
    job_id: Annotated[int, Field(gt=0)] | None = None
    verified_ids: Annotated[list[Annotated[str, StringConstraints(pattern=r"^[A-Z]{2,5}\d{2,3}$")]],
                            Field(max_length=200)] = Field(default_factory=list)
    allow_partial: bool = False
    report_errors: bool = False


@router.post("/experience-gaps/confirm")
def confirm_gaps(body: ConfirmGaps, request: Request, conn: Conn):
    """Add every line you confirmed as true in one go: each job's resume is then written once, for all of them."""
    if not body.items and not body.verified_ids:
        raise HTTPException(422, "Select at least one bullet for the résumé.")
    records, apps, rejected = gap_review.confirm_many(
        conn, [(i.id, i.owner, i.text) for i in body.items],
        allow_partial=body.allow_partial, report_errors=body.report_errors,
        job_id=body.job_id, verified_ids=tuple(body.verified_ids))
    prep = preparer(request)
    return {"record_ids": records, "application_ids": apps,
            "rejected": rejected,
            "preparations": [prep.refresh_resume(aid) for aid in apps]}


@router.delete("/experience-gaps/{suggestion_id}")
def dismiss_gap(suggestion_id: int, conn: Conn):
    if not conn.execute("UPDATE gap_suggestions SET state='dismissed' WHERE id=? AND state='pending'",
                        (suggestion_id,)).rowcount:
        raise NotFoundError("That technical gap is no longer on your review list.")
    conn.commit()
    return {"dismissed": True}


@router.post("/experience-gaps/{suggestion_id}/reopen")
def reopen_gap(suggestion_id: int, conn: Conn):
    """Undo "not my experience"."""
    if not conn.execute("UPDATE gap_suggestions SET state='pending' WHERE id=? AND state='dismissed'",
                        (suggestion_id,)).rowcount:
        raise NotFoundError("That technical gap is no longer on your review list.")
    conn.commit()
    return {"dismissed": False}
