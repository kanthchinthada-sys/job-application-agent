"""Every résumé look, printed by Chromium: as long as the original, inside the page, and readable by a parser."""

from io import BytesIO

import pytest
from pypdf import PdfReader

from app import layout, resume_looks, resume_match, resume_pdf_review
from app.resume_render import render
from tests.test_layout import big_resume

pytestmark = pytest.mark.e2e

_BOX = """() => {
  const host = document.querySelector('.smart-justify'), page = document.documentElement.clientWidth;
  const li = [...host.querySelectorAll('li')].map(e => e.getBoundingClientRect());
  const out = [...host.querySelectorAll('*')].map(e => e.getBoundingClientRect()).filter(r => r.width);
  return {height: host.getBoundingClientRect().height, width: Math.min(...li.map(r => r.width)),
          left: Math.min(...out.map(r => r.left)), right: page - Math.max(...out.map(r => r.right)),
          overflow: host.scrollWidth - host.clientWidth};
}"""


def _measure(browser, html):
    page = browser.new_page(viewport={"width": 816, "height": 1056})
    page.set_content(html)
    page.emulate_media(media="print")
    page.evaluate("() => window.smartJustify()")
    box = page.evaluate(_BOX)
    pdf = page.pdf(format="Letter", prefer_css_page_size=True, print_background=True)
    page.close()
    return box, pdf


def _resume(look=None):
    resume = big_resume(roles=(9, 7, 5, 4), project=4, groups=8, skills_per_group=9)
    resume.contact = {"email": "jordan.sample.fictional@example.com", "phone": "555-0100",
                      "links": ["https://www.linkedin.com/in/jordan-sample-fictional", "https://github.com/jordan-fictional"]}
    for role in resume.experience:
        role.location = "Exampleville, ON (fictional)"
    resume.look = look
    return resume


@pytest.mark.parametrize("number", range(1, 10))           # together: every choice of every axis
def test_a_look_takes_no_more_room_than_the_original_and_stays_readable(browser, number):
    original, original_pdf = _measure(browser, render(_resume(), "SDET", "Example (fictional)"))
    resume = _resume(resume_looks.at(number))
    box, pdf = _measure(browser, render(resume, "SDET", "Example (fictional)"))
    assert original["height"] * 0.93 < box["height"] <= original["height"] * 1.02, resume.look
    assert abs(box["width"] - original["width"]) <= 3
    assert box["left"] >= 40 and box["right"] >= 40 and box["overflow"] <= 12     # inside the page margins
    assert len(PdfReader(BytesIO(pdf)).pages) <= len(PdfReader(BytesIO(original_pdf)).pages)
    coverage = resume_match.Coverage.model_construct(rows=[])
    assert resume_pdf_review.check(pdf, resume, coverage).issues == []


def test_the_page_fitting_works_with_the_heaviest_look(monkeypatch):
    monkeypatch.setenv("JOB_AGENT_PAGE_MEASURE", "auto")
    resume = big_resume(roles=(14, 12, 8, 6), groups=7)
    resume.look = "trebuchet/frame/center/navy/arrow/dotted/ruled"
    report = layout.fit_measured(resume, lambda x: render(x, "SDET (fictional)", "Example (fictional)"), {})
    assert report["measured"] and report["fits"] and report["printed_pages"] == 2
