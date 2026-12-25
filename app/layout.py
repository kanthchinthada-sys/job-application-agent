"""Estimate how many printed pages a tailored resume takes (Letter, 10.5pt Times, the layout in resume_render).

Counted in text lines of the body font. The constants are calibrated against Chrome's print output
(tests/test_layout.py and scripts/calibrate_layout.py); the estimate errs slightly long, so a resume that
fits here fits on paper.
"""

import math
import re
from io import BytesIO

from app import resume_looks
from app.errors import ConflictError

CHARS_PER_LINE = 112        # full-width paragraph (summary, skills)
CHARS_PER_BULLET_LINE = 108  # bullets are indented
LINES_PER_PAGE = 54.5       # estimated lines per page when no browser can measure (cautious)


def _lines(text: str, width: float) -> int:
    return max(1, math.ceil(len(text) / width))


def bullet_lines(text: str) -> float:
    return _lines(text, CHARS_PER_BULLET_LINE) + 0.08


def estimate_lines(resume) -> float:
    wide = resume_looks.line_width(getattr(resume, "look", None))
    chars, bullet_chars = CHARS_PER_LINE * wide, CHARS_PER_BULLET_LINE * wide
    total = 2.1 + 1 + 0.9                                    # name, contact line, rule
    total += 1.6 + _lines(resume.summary, chars)    # heading + summary
    total += 1.6
    for g in resume.skill_groups or [{"name": "", "skills": resume.skills}]:
        total += _lines(f"{g['name']}: " + ", ".join(g["skills"]), chars) + 0.25
    total += 1.6
    for r in resume.experience:
        total += 2 + 0.55                                    # company/dates line, title, gap
        total += sum(_lines(b.text, bullet_chars) + 0.08 for b in r.bullets)
        if r.recognition:
            total += _lines("Recognition: " + r.recognition, chars) + 0.15
    if resume.projects:
        total += 1.6
        for p in resume.projects:
            total += 1 + 0.55
            items = p.get("highlights") or [p.get("description", "")]
            total += sum(_lines(h, bullet_chars) + 0.08 for h in items)
            if p.get("skills"):
                total += _lines("Tech: " + ", ".join(p["skills"]), bullet_chars)
    if resume.education:
        total += 1.6 + 2 * len(resume.education)
    if resume.certifications:
        total += 1.6 + len(resume.certifications)
    if resume.achievements:
        total += 1.6 + sum(_lines(a, chars) for a in resume.achievements)
    return total


def estimate_pages(resume) -> float:
    return estimate_lines(resume) / LINES_PER_PAGE


# ---------------------------------------------------------------------------
# Fit a resume on N pages by removing the least important content first
# ---------------------------------------------------------------------------

MAX_PAGES = 2
MIN_SUMMARY_LINES = 5
MIN_SKILL_HEADINGS = 8
MAX_PROJECT_POINTS = 5
TRIM_STEPS = (1, 2, 4, 6, 8, 11, 15)    # estimated lines taken off, step by step, for a strict two-page resume
SAFETY_LINES = 3                       # page breaks never fall exactly at the end of a page
# Default minimum bullets per role, most recent first. Each user sets their own in profile.resume_settings.
MIN_BULLETS = [6, 4, 3, 3, 2]
MIN_PROJECT_BULLETS = {"default": 3, "ai": 5}
HEADING_CAPS = [18, 14, 11, 9, 7]      # items per skill heading, tightened step by step
ROLE_WEIGHT = [1.0, 1.0, 0.9, 0.9, 0.9]     # above the minimums, the least relevant bullet goes first


def fit(resume, scores: dict[str, float] | None = None, ai_or_fde: bool = False,
        max_pages: int = MAX_PAGES, budget_override: float | None = None, min_bullets=None,
        protect: list[str] | None = None, added_ids: set[str] | None = None) -> dict:
    """Trim `resume` in place until it fits `max_pages`. Returns what was removed.

    Order: skills headings are tightened (named tools are kept longest), then the least relevant bullets go,
    weighed by role recency, never below each role's minimum. Nothing is reworded or invented.
    """
    scores = scores or {}
    # the job's keywords: skills and bullets that contain them are trimmed last (they are what an ATS looks for)
    keys = [k.lower() for k in (protect or []) if k.strip()]

    def has_key(text: str) -> int:
        from app.ats import resume_has            # the same test the ATS score uses
        return sum(1 for k in keys if resume_has(text, k))

    budget = budget_override if budget_override is not None else max_pages * LINES_PER_PAGE - SAFETY_LINES
    removed: list[str] = []
    trimmed_skills: list[str] = []

    def over() -> bool:
        return estimate_lines(resume) > budget

    def cap_skills(cap: int):
        from app.selection import _is_tool
        for g in resume.skill_groups:
            if len(g["skills"]) > cap:
                g["skills"].sort(key=lambda s: not has_key(s))       # stable: job keywords first
                # among those, a skill that adds a job keyword the resume doesn't show yet comes first;
                # one that only repeats a keyword ("API testing" next to "API and integration testing") after
                from app.ats import resume_has
                shown = " ".join([getattr(resume, "summary", "") or ""] + [b.text for r in resume.experience for b in r.bullets])
                covered = {k for k in keys if resume_has(shown, k)}
                first, later = [], []
                for s in g["skills"]:
                    mine = {k for k in keys if resume_has(s, k)}
                    (first if mine - covered else later).append(s)
                    covered |= mine
                g["skills"] = first + [s for s in later if has_key(s)] + [s for s in later if not has_key(s)]
                keep = g["skills"][:cap]
                # make room for named tools before generic phrases
                extra_tools = [s for s in g["skills"][cap:] if _is_tool(s)]
                generic = [s for s in keep if not _is_tool(s) and not has_key(s)]   # job keywords stay
                while extra_tools and generic:
                    keep.remove(generic.pop())
                    keep.append(extra_tools.pop(0))
                trimmed_skills.extend(s for s in g["skills"] if s not in keep)
                g["skills"] = keep

    def bullet_candidates():
        out = []
        for i, role in enumerate(resume.experience):
            mins = min_bullets or MIN_BULLETS
            floor = mins[min(i, len(mins) - 1)]
            if len(role.bullets) <= floor:
                continue
            w = ROLE_WEIGHT[min(i, len(ROLE_WEIGHT) - 1)]
            ordinary = [b for b in role.bullets if not b.cites(added_ids)] if added_ids else []
            lead = ordinary[0] if len(ordinary) == 1 and len(role.bullets) > 1 else None
            for j, b in enumerate(role.bullets):
                if b is lead:
                    continue
                base = scores.get(b.source_id or "", 0.0) + 3.0 * has_key(b.text)
                out.append((base * w - 0.01 * j, ("role", i, j), b.source_id or b.text[:40]))
        for i, proj in enumerate(resume.projects):
            items = proj.get("highlights") or []
            floor = MIN_PROJECT_BULLETS["ai" if ai_or_fde else "default"]
            if len(items) <= floor:
                continue
            w = 1.1 if ai_or_fde else 0.6           # AI/FDE roles: the LLM project outranks older bullets
            ids = proj.get("highlight_ids") or [None] * len(items)
            ordinary = [j for j, rid in enumerate(ids) if rid not in added_ids] if added_ids else []
            lead = ordinary[0] if len(ordinary) == 1 and len(items) > 1 else None
            for j, h in enumerate(items):
                if j == lead:
                    continue
                base = scores.get(ids[j] or "", 0.0)
                base += 3.0 * has_key(h)
                out.append(((base or (len(items) - j)) * w - 0.01 * j, ("project", i, j), h[:40]))
        return out

    for cap in HEADING_CAPS[:2]:
        if not over():
            break
        cap_skills(cap)
    while over():
        cands = bullet_candidates()
        if not cands:
            break
        _, where, label = min(cands, key=lambda c: c[0])
        kind, i, j = where
        if kind == "role":
            resume.experience[i].bullets.pop(j)
        else:
            resume.projects[i]["highlights"].pop(j)
            if resume.projects[i].get("highlight_ids"):
                resume.projects[i]["highlight_ids"].pop(j)
        removed.append(label)
    for cap in HEADING_CAPS[2:]:
        if not over():
            break
        cap_skills(cap)
    return {"estimated_pages": round(estimate_lines(resume) / (budget + SAFETY_LINES) * max_pages, 2),
            "max_pages": max_pages, "fits": not over(), "removed_bullets": removed, "skills_left_out": trimmed_skills}


# ---------------------------------------------------------------------------
# Measure with a real browser when one is available (Playwright + Chromium, as used by the browser tests)
# ---------------------------------------------------------------------------

import copy
import os

PRINTED_LINES_PER_PAGE = 54.8          # Letter, 0.5in margins, 10.5pt x 1.25 line height
PAGE_BREAK_WASTE = 3.0                 # lines lost where pages break


def browser_measure(html: str) -> tuple[float, int] | None:
    """(printed body lines, PDF pages) from Chromium, or None if no browser is available.

    Runs in its own thread: Playwright's sync API refuses to start inside a thread that already runs it.
    """
    if os.environ.get("JOB_AGENT_PAGE_MEASURE", "auto") == "off":
        return None
    from app import browser as chromium

    def measure(b):
        page = chromium.print_page(b, html)
        try:
            height = page.evaluate("() => document.querySelector('[contenteditable]').getBoundingClientRect().height")
            pdf = page.pdf(format="Letter", prefer_css_page_size=True)
        finally:
            page.close()
        return height / (10.5 * 1.25 * 96 / 72), pdf.count(b"/Type /Page") - pdf.count(b"/Type /Pages")
    try:
        return chromium.run(measure, timeout=60)      # one Chromium, kept open between measurements
    except Exception:            # no Chromium installed, sandbox issues, ...: fall back to the estimate
        return None


def fit_measured(resume, render_html, scores=None, ai_or_fde=False, max_pages: int = MAX_PAGES, min_bullets=None,
                 measure=browser_measure, protect: list[str] | None = None, added_ids: set[str] | None = None) -> dict:
    """Fit using the estimate, calibrated by one real measurement, then confirm with the browser.

    `render_html(resume) -> str`. Without a browser this is the same as `fit` (cautious estimate).
    """
    original = copy.deepcopy(resume)
    first = measure(render_html(resume))
    if first is None:
        report = fit(resume, scores, ai_or_fde, max_pages, min_bullets=min_bullets, protect=protect, added_ids=added_ids)
        report["measured"] = False
        return report
    real_lines, first_pages = first
    if first_pages <= max_pages:              # nothing to take off (fill_pages closes a gap at the end)
        report = {"estimated_pages": float(max_pages), "max_pages": max_pages, "removed_bullets": [],
                  "skills_left_out": [], "measured": True, "printed_pages": first_pages,
                  "fits": first_pages == max_pages,
                  "measurements": 1}
        return report
    factor = real_lines / max(1.0, estimate_lines(resume))   # how this content prints vs the estimate
    capacity = max_pages * PRINTED_LINES_PER_PAGE - PAGE_BREAK_WASTE
    tries: dict[float, tuple] = {}

    def attempt_at(tighten: float, floors=min_bullets):
        attempt = copy.deepcopy(original)
        rep = fit(attempt, scores, ai_or_fde, max_pages, budget_override=(capacity - tighten) / factor,
                  min_bullets=floors, protect=protect, added_ids=added_ids)
        result = measure(render_html(attempt))
        tries[tighten] = (attempt, rep, result[1] if result else None)
        return tries[tighten]

    # Exactly `max_pages` pages: the FULLEST version that still fits. Binary search on how much to trim
    # (more trimming never makes it longer), each step measured in the browser.
    lo, hi = -20.0, 45.0                     # lo: keeps the most content; hi: trims hard
    best = None
    if attempt_at(hi)[2] is not None and tries[hi][2] <= max_pages:
        best = hi
        while hi - lo > 1.5:
            mid = round((lo + hi) / 2, 1)
            if (p := attempt_at(mid)[2]) is not None and p <= max_pages:
                best, hi = mid, mid
            else:
                lo = mid
        attempt, report, pages = tries[best]
    else:
        # Even hard trimming within the minimum bullets per role doesn't fit: go below the minimums, least
        # relevant first, and say so.
        attempt, report, pages = attempt_at(hi, floors=[3, 3, 2, 2, 2])
        report.setdefault("warnings", []).append(
            "Went below the minimum bullets per role to keep the resume on two pages.")
    resume.__dict__.update(attempt.__dict__)
    report.update({"measured": True, "printed_pages": pages, "fits": pages == max_pages,
                   "measurements": len(tries) + 1})
    return report


def strict_role_minimums(profile) -> dict[tuple[str, str], int]:
    floors = profile.resume_settings.min_bullets or MIN_BULLETS
    return {(role.company, role.start_date): floors[min(i, len(floors) - 1)] for i, role in enumerate(profile.experience)}


def strict_content_issues(resume, profile) -> list[str]:
    from app.resume_render import project_points

    issues = []
    headings = {g["name"].strip().casefold() for g in resume.skill_groups
                if g["name"].strip() and any(skill.strip() for skill in g["skills"])}
    if len(headings) < MIN_SKILL_HEADINGS:
        issues.append(f"Core Skills has {len(headings)} headings and needs at least {MIN_SKILL_HEADINGS}.")
    roles = {(role.company, role.start_date): role.bullets for role in resume.experience}
    for key, minimum in strict_role_minimums(profile).items():
        count = len({" ".join(b.text.casefold().split()) for b in roles.get(key, []) if b.text.strip()})
        if count < minimum:
            issues.append(f"{key[0]} has {count} bullets and needs at least {minimum}.")
    points = sum(len(project_points(p)) for p in resume.projects)
    if points > MAX_PROJECT_POINTS:
        issues.append(f"Projects has {points} bullets and allows at most {MAX_PROJECT_POINTS}.")
    return issues


def render_pdf(html: str, inspect_summary: bool = False) -> bytes | tuple[bytes, int]:
    """Print the same Chromium page for layout validation, downloads and attachments."""
    from app import browser as chromium

    def make(browser):
        page = chromium.print_page(browser, html)
        try:
            page.evaluate("() => window.smartJustify?.()")
            lines = page.evaluate("""() => {
                const summary = document.querySelector('.resume-summary');
                if (!summary?.textContent.trim()) return 0;
                const range = document.createRange();
                range.selectNodeContents(summary);
                return new Set([...range.getClientRects()].filter(r => r.width > 0).map(r => Math.round(r.top))).size;
            }""") if inspect_summary else 0
            pdf = page.pdf(format="Letter", prefer_css_page_size=True, print_background=True)
            return (pdf, lines) if inspect_summary else pdf
        finally:
            page.close()

    return chromium.run(make, timeout=60)


def _pdf_pages(data: bytes) -> int:
    from pypdf import PdfReader

    return len(PdfReader(BytesIO(data)).pages)


# How far a résumé may be opened up to fill its last page: (text size, side margin in inches, most line spacing).
# The first step only adds air; the later ones end at a plain 12pt document with one-inch margins. A spacing above 1 (for a
# short career) only adds room between points and sections. It starts below 0, at the line height
# of the compact layout.
COMPACT_GAP = -0.33
SPACING_STEPS = [(1.0, 0.6, 0.5), (1.03, 0.7, 0.6), (1.07, 0.8, 0.7), (1.1, 0.9, 0.85), (1.143, 1.0, 1.0),
                 (1.143, 1.0, 5.0)]
FULL_WITHIN = 1.5                      # lines that may stay empty at the bottom of the last page
LINE_PT = 13.125


def end_margin(resume) -> float:
    """Top and bottom page margin, in inches."""
    step = resume.print_spacing["step"] if resume.print_spacing else 0
    return min(0.9, 0.5 + 0.1 * step) if step else 0.42 if resume.print_layout == "compact" else 0.5


def blank_lines(pdf: bytes, bottom_margin: float = 0.5) -> float:
    """Empty text lines between the last printed line and the bottom margin of the last page."""
    from pypdf import PdfReader

    last = PdfReader(BytesIO(pdf)).pages[-1]
    ys: list[float] = []

    def visit(text, cm, tm, _font, _size):
        if text.strip():
            ys.append(tm[4] * cm[1] + tm[5] * cm[3] + cm[5])
    last.extract_text(visitor_text=visit)
    return max(0.0, (min(ys) - 3 - bottom_margin * 72) / LINE_PT) if ys else 0.0


def fill_pages(resume, render_html, max_pages: int = MAX_PAGES) -> dict | None:
    """Make the résumé end at the bottom of its last page, by spacing only: not a word is added or removed.

    Too little text for the pages gets more line spacing, then slightly larger text and wider margins; a line or two
    too much gets the compact layout. Every try is printed and measured. Returns {printed_pages, blank_lines}, or None
    when there is no browser to measure with."""
    if os.environ.get("JOB_AGENT_PAGE_MEASURE", "auto") == "off":
        return None

    def print_at(spacing: dict | None) -> tuple[int, float]:
        resume.print_spacing = spacing
        data = render_pdf(render_html(resume))
        return _pdf_pages(data), blank_lines(data, end_margin(resume))

    try:
        pages, blank = print_at(None)
        if pages > max_pages and resume.print_layout != "compact":
            before = resume.print_layout
            resume.print_layout = "compact"
            pages, blank = print_at(None)
            if pages > max_pages:
                resume.print_layout = before
        best = (pages, -blank, None)
        if pages < max_pages or (pages == max_pages and blank > FULL_WITHIN):
            overfull = 0
            for step, (_, _, most) in enumerate(SPACING_STEPS):
                pages, blank = print_at({"step": step, "gap": most})
                if pages <= max_pages:
                    best = max(best, (pages, -blank, {"step": step, "gap": most}), key=lambda b: b[:2])
                    if pages == max_pages and blank <= FULL_WITHIN:
                        break
                    continue
                low, high = COMPACT_GAP, most                 # full stretch is too long: the most that still fits
                for _ in range(7):
                    gap = round((low + high) / 2, 4)
                    pages, blank = print_at({"step": step, "gap": gap})
                    if pages > max_pages:
                        high = gap
                        continue
                    low = gap
                    best = max(best, (pages, -blank, {"step": step, "gap": gap}), key=lambda b: b[:2])
                    if pages == max_pages and blank <= FULL_WITHIN / 2:
                        break
                # A paragraph that jumps to the next page can leave a few lines: another text size breaks elsewhere.
                overfull += 1
                if (best[0] == max_pages and -best[1] <= FULL_WITHIN) or overfull == 3:
                    break
        # what is still left goes between the points of the last page only, so page one keeps its breaks
        base = best[2] or {"step": 0, "gap": COMPACT_GAP if resume.print_layout == "compact" else 0.0}
        roles = len(resume.experience)
        for start in dict.fromkeys((roles // 2, roles - 1, roles)):
            if best[0] != max_pages or not FULL_WITHIN / 2 < -best[1] <= 8:
                break
            low, high = 0.0, 5.0
            for _ in range(6):
                extra = round((low + high) / 2, 3)
                spacing = {**base, "tail_from": start, "tail": extra}
                pages, blank = print_at(spacing)
                if pages > max_pages:
                    high = extra
                    continue
                low = extra
                best = max(best, (pages, -blank, spacing), key=lambda b: b[:2])
                if pages == max_pages and blank <= FULL_WITHIN / 2:
                    break
        resume.print_spacing = best[2]
        return {"printed_pages": best[0], "blank_lines": round(-best[1], 1), "fits": best[0] == max_pages}
    except Exception:                    # no Chromium: the page is left as it was
        resume.print_spacing = None
        return None


def _strict_error(issues: list[str]) -> ConflictError:
    return ConflictError("Résumé does not meet strict PDF requirements. " + " ".join(issues))


def strict_pdf(resume, profile, render_html) -> bytes:
    if issues := strict_content_issues(resume, profile):
        raise _strict_error(issues)
    data, lines = render_pdf(render_html(resume), inspect_summary=True)
    pages = _pdf_pages(data)
    issues = []
    if lines < MIN_SUMMARY_LINES:
        issues.append(f"Professional Summary prints on {lines} lines and needs at least {MIN_SUMMARY_LINES}.")
    if pages != MAX_PAGES:
        issues.append(f"The résumé prints on {pages} pages and needs exactly {MAX_PAGES}.")
    if issues:
        raise _strict_error(issues)
    return data


def fit_strict(resume, profile, render_html, scores=None, protect=None, allow_trim=True,
               added_ids: set[str] | None = None) -> dict:
    """Adjust layout without permitting any role to go below its minimum."""
    if issues := strict_content_issues(resume, profile):
        raise _strict_error(issues)
    floors = strict_role_minimums(profile)
    attempts = 0
    pages = 0
    # everything first; then a little less each time, so an overflow of two lines doesn't cost every spare bullet
    full = estimate_lines(resume)
    budgets = [None, *(full - less for less in TRIM_STEPS if full > less), 0] if allow_trim else [None]
    for budget in budgets:
        candidate = resume.model_copy(deep=True)
        report = {"removed_bullets": [], "skills_left_out": []}
        if budget is not None:
            report = fit(candidate, scores, budget_override=budget,
                         min_bullets=[floors.get((r.company, r.start_date), 0) for r in candidate.experience],
                         protect=protect, added_ids=added_ids)
        for style in ("standard", "compact"):
            candidate.print_layout, candidate.print_spacing, candidate.page_break_before_role = style, None, None
            data, lines = render_pdf(render_html(candidate), inspect_summary=True)
            attempts += 1
            pages = _pdf_pages(data)
            if lines < MIN_SUMMARY_LINES:
                raise _strict_error([f"Professional Summary prints on {lines} lines and needs at least {MIN_SUMMARY_LINES}."])
            if pages > MAX_PAGES:
                continue
            filled = fill_pages(candidate, render_html) or {"printed_pages": pages}
            pages = filled["printed_pages"]
            if pages == MAX_PAGES:
                if issues := strict_content_issues(candidate, profile):
                    raise _strict_error(issues)
                resume.__dict__.update(candidate.__dict__)
                return {**report, "estimated_pages": MAX_PAGES, "max_pages": MAX_PAGES, "summary_lines": lines,
                        "measured": True, "measurements": attempts, **filled, "fits": True}
    raise _strict_error([f"The résumé prints on {pages} pages and needs exactly {MAX_PAGES} with all section minimums."])
