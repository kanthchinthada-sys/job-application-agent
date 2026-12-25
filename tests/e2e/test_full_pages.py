"""Chromium prints it: a short career and a long one both end at the bottom of page two, in every kind of format."""

from io import BytesIO

import pytest
from pypdf import PdfReader

from app import layout, resume_looks, resume_match, resume_pdf_review
from app.resume_render import render
from tests.test_layout import big_resume

pytestmark = pytest.mark.e2e


@pytest.fixture(autouse=True)
def _measure(monkeypatch):
    monkeypatch.setenv("JOB_AGENT_PAGE_MEASURE", "auto")


def _render(resume):
    return render(resume, "SDET (fictional)", "Example (fictional)")


@pytest.mark.parametrize("look", [None, *map(resume_looks.at, range(1, 8))])
@pytest.mark.parametrize("roles", [(5, 4), (6, 5, 4), (8, 6, 4, 3)])
def test_the_last_page_is_full(roles, look):
    resume = big_resume(roles=roles, project=0, groups=8, skills_per_group=6)
    resume.look = look
    words = resume.model_dump(exclude={"print_spacing", "print_layout"})
    report = layout.fill_pages(resume, _render)
    assert report["printed_pages"] == 2 and report["blank_lines"] <= 2, (resume.print_spacing, report)
    assert resume.model_dump(exclude={"print_spacing", "print_layout"}) == words          # spacing only
    pdf = layout.render_pdf(_render(resume))
    assert len(PdfReader(BytesIO(pdf)).pages) == 2
    assert resume_pdf_review.check(pdf, resume, resume_match.Coverage.model_construct(rows=[])).issues == []


def test_blank_lines_sees_an_empty_half_page():
    resume = big_resume(roles=(2,), project=0, groups=2, skills_per_group=3)
    assert layout.blank_lines(layout.render_pdf(_render(resume))) > 10


def test_a_career_too_short_for_two_pages_is_reported_not_padded():
    resume = big_resume(roles=(2,), project=0, groups=2, skills_per_group=3)
    report = layout.fill_pages(resume, _render)
    assert report["printed_pages"] <= 2 and report["blank_lines"] > 4
