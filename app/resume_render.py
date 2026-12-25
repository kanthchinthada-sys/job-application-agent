"""Render a tailored resume (JSON) as a printable HTML page in the user's own resume style.

The content and its order are the same for everyone; the design comes from ``resume.look`` (app/resume_looks.py), which
restyles the original layout: serif font, large bold name, contact line joined by " | ", a heavy rule,
bold upper-case section headings, "Company | Location" with right-aligned dates, bold title, bullet list,
"Recognition:" under the role it belongs to, headed skill groups, plain certification lines.

Open it in the browser and use File > Print > Save as PDF. Text is editable on the page for last-minute
tweaks before printing; those tweaks are not saved back to the app.
"""

import re
from datetime import datetime
from html import escape

from app import layout, resume_looks
from app.tailoring import TailoredResume


def _month(ym: str | None) -> str:
    if not ym:
        return "Present"
    return datetime.strptime(ym, "%Y-%m").strftime("%b %Y")


def _short_link(url: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", str(url)).rstrip("/")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]


def project_points(project: dict) -> list[str]:
    return project.get("highlights") or _sentences(project.get("description", ""))



_BROWSER_TOOLBAR_CSS = """
  .toolbar { display:flex; align-items:center; flex-wrap:wrap; gap:8px 12px; font:14px/1.4 system-ui,sans-serif;
             background:#eef2ff; padding:8px 12px; border-radius:8px; margin-bottom:16px; }
  .toolbar a { color:#2457c5; }
  .toolbar :is(a, button) { display:inline-flex; align-items:center; min-height:44px; }
  .toolbar button { font:inherit; cursor:pointer; padding:0 8px; }
  @media screen and (max-width:760px) { body { padding-inline:12px; } }
  @media print { .toolbar { display:none; } }
  .embedded .toolbar { display:none; }
"""

def render(resume: TailoredResume, job_title: str, company: str, download_url: str | None = None) -> str:
    c = resume.contact
    spacing = resume.print_spacing
    contact = " | ".join(f"<span>{escape(x)}</span>" for x in [c.get("email"), c.get("phone"), *[_short_link(u) for u in c.get("links", [])]] if x)

    if resume.skill_groups:
        skills = "".join(f"<p class='skill'><b>{escape(g['name'])}:</b> {escape(', '.join(g['skills']))}</p>"
                         for g in resume.skill_groups)
    else:
        skills = f"<p class='skill'>{escape(', '.join(resume.skills))}</p>"

    def tail(i: int) -> str:
        """Marks what gets the extra room on the last page: roles from `tail_from` on, and all that follows them."""
        return " tail" if spacing and i >= spacing.get("tail_from", len(resume.experience) + 1) else ""

    def role_html(i, r) -> str:
        where = escape(r.company) + (f" | {escape(r.location)}" if r.location else "")
        recognition = f"<p class='recog'><b>Recognition:</b> {escape(r.recognition)}</p>" if r.recognition else ""
        page_break = " start-page" if i > 0 and i == resume.page_break_before_role else ""
        return f"""<div class="role{page_break}{tail(i)}">
          <div class="line"><b>{where}</b><b class="when">{_month(r.start_date)} - {_month(r.end_date)}</b></div>
          <div class="title"><b>{escape(r.title)}</b></div>
          <ul>{"".join(f"<li>{escape(b.text)}</li>" for b in r.bullets)}</ul>{recognition}
        </div>"""

    roles = "".join(role_html(i, r) for i, r in enumerate(resume.experience))

    def project_html(p):
        points = "".join(f"<li>{escape(s)}</li>" for s in project_points(p))
        tech = f"<b>Tech:</b> {escape(', '.join(p['skills']))}" if p.get("skills") else ""
        if tech and not resume.print_layout:
            points += f"<li>{tech}</li>"
            tech = ""
        return f"""<div class="role{tail(len(resume.experience))}">
          <div class="line"><span><b>{escape(p['name'])}</b>{' | ' + escape(_short_link(p['link'])) if p.get('link') else ''}</span></div>
          <ul>{points}</ul>{f"<p class='project-tech'>{tech}</p>" if tech else ''}
        </div>"""

    projects = "".join(project_html(p) for p in resume.projects)
    education = "".join(
        f"<p class='plain'><b>{escape(e['degree'])}</b> | {escape(e['institution'])}<br>"
        f"{escape(e.get('location') or '')}{' | ' if e.get('location') and e.get('start_date') else ''}"
        f"{(_month(e.get('start_date')) + ' - ' + _month(e.get('end_date'))) if e.get('start_date') else ''}</p>"
        for e in resume.education
    )
    certs = "".join(f"<div>{escape(x)}</div>" for x in resume.certifications)
    achievements = "".join(f"<div>{escape(x)}</div>" for x in resume.achievements)
    actions = (f'<a href="{escape(download_url)}">Download verified PDF</a>' if download_url else
               'Click any text to tweak it, then <button type="button" onclick="window.print()">Print / Save as PDF</button>'
               ' (tweaks here are not saved).')
    experience_heading = "<h2 class='start-page'>" if resume.page_break_before_role == 0 else "<h2>"
    compact = resume.print_layout == "compact"
    after = f"<h2 class='{tail(len(resume.experience)).strip()}'>" if tail(len(resume.experience)) else "<h2>"
    side = layout.SPACING_STEPS[spacing["step"]][1] if spacing else 0.6
    top = f"{layout.end_margin(resume):.2f}in"
    width = f"{8.5 - 2 * side:.1f}in"
    classes = " ".join(name for name, on in (("compact", compact), ("spaced", spacing)) if on)

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(resume.name)} - Resume - {escape(company)}</title>
<style>
{_page_css(top, f"{side}in")}
  body {{ font: 10.5pt/1.25 "Times New Roman", Times, serif; color:#000; max-width: {width}; margin: 24px auto; }}
  h1 {{ font-size: 25pt; margin: 0 0 2px; font-weight: bold; }}
  .contact {{ font-size: 10pt; margin-bottom: 6px; }}
  hr.rule {{ border: 0; border-top: 2.5px solid #000; margin: 4px 0 12px; }}
  h2 {{ font-size: 11pt; font-weight: bold; text-transform: uppercase; margin: 12px 0 5px; }}
  p {{ margin: 0; text-align: justify; }}
  p.skill {{ margin: 0 0 3px; }}
  p.plain {{ text-align: left; }}
  .role {{ margin-bottom: 7px; }}
  .line {{ display: flex; justify-content: space-between; gap: 12px; }}
  ul {{ margin: 2px 0 0 0; padding-left: 18px; }}
  li {{ text-align: justify; margin: 0 0 1px; }}
  .recog {{ margin-top: 2px; }}
  .project-tech {{ margin: 2px 0 0; }}
  .compact {{ line-height: 1.16; }}
  .compact .resume-summary {{ line-height: 1.25; }}
  .compact h2 {{ margin: 8px 0 4px; }}
  .compact p.skill {{ margin-bottom: 2px; }}
  .compact li {{ margin-bottom: 0; }}
  .compact .role {{ margin-bottom: 5px; }}
  {resume_looks.css(resume.look)}
  {_spacing_css(spacing, resume.look)}
  h2, .line, .role > div:not(.line) {{ break-after: avoid; page-break-after: avoid; }}  /* headings stay with their text */
  li, p.skill {{ break-inside: avoid; page-break-inside: avoid; }}
  {_BROWSER_TOOLBAR_CSS}
  @media print {{ body {{ margin: 0; }} .start-page {{ break-before: page; }} }}
</style>
<script>if (window.self !== window.top) {{   // shown inside the app as a preview: read-only, no toolbar
  document.documentElement.classList.add('embedded');
  addEventListener('DOMContentLoaded', () =>
    document.querySelectorAll('[contenteditable]').forEach(e => e.setAttribute('contenteditable', 'false')));
}}</script></head>
<body{f' class="{classes}"' if classes else ''}>
<div class="toolbar"><a href="/ui/" onclick="if (history.length > 1) {{ history.back(); return false; }}">← Back to the app</a>
  <span>Tailored for <b>{escape(job_title)}</b> at <b>{escape(company)}</b>.</span>
  <span>{actions}</span></div>
{_sheet(f'''<div class="smart-justify" data-print-width="{width}" contenteditable="{'false' if download_url else 'true'}" spellcheck="true">
<div class="head"><h1>{escape(resume.name)}</h1>
{f'<div class="contact">{contact}</div>' if contact else ""}</div>
<hr class="rule">
<h2>Professional Summary</h2><p class="resume-summary">{escape(resume.summary)}</p>
<h2>Core Skills</h2><div class="skills">{skills}</div>
{experience_heading}Professional Experience</h2>{roles}
{f'{after}Projects</h2>{projects}' if projects else ''}
{f'{after}Education</h2>{education}' if education else ''}
{f'{after}Certifications and Professional Development</h2>{certs}' if certs else ''}
{f'{after}Achievements</h2>{achievements}' if achievements else ''}
</div>''')}
</body></html>"""


SMART_JUSTIFY = r"""(function () {
  // Smart justification: justified text keeps its look, but a paragraph whose lines would show big gaps
  // between words gets a tiny, invisible spacing tweak that re-breaks its lines more evenly.
  // No hyphenation: hyphens would split keywords ("Kuber-netes") for ATS text readers.
  function lines(el) {
    var prev = el.style.textAlign; el.style.textAlign = 'left';
    var box = el.getBoundingClientRect(), right = box.right - parseFloat(getComputedStyle(el).paddingRight);
    var map = {}, keys = [], w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT), n;
    while ((n = w.nextNode())) {
      var re = /\S+/g, m;
      while ((m = re.exec(n.data))) {
        var r = document.createRange(); r.setStart(n, m.index); r.setEnd(n, m.index + m[0].length);
        var rs = r.getClientRects();
        for (var i = 0; i < rs.length; i++) {
          var k = Math.round(rs[i].top);
          if (!map[k]) { map[k] = {right: rs[i].right, words: 0}; keys.push(k); }
          map[k].right = Math.max(map[k].right, rs[i].right); map[k].words++;
        }
      }
    }
    el.style.textAlign = prev;
    keys.sort(function (a, b) { return a - b; });
    var worst = 0;
    for (var j = 0; j < keys.length - 1; j++) {
      var L = map[keys[j]];
      if (L.words > 1) worst = Math.max(worst, (right - L.right) / (L.words - 1));
    }
    return {count: keys.length, worst: worst};
  }
  function tune(el) {
    el.style.letterSpacing = ''; el.style.wordSpacing = ''; el.style.textAlign = '';
    var base = lines(el);
    if (base.count < 2 || base.worst <= 3) return;
    var best = {ls: 0, ws: 0, worst: base.worst};
    // never narrower spaces between words: in the saved PDF, text readers (and ATS parsers) would see
    // "Jenkinsfailures" for "Jenkins failures"; only a hair of letter spacing, and wider word spacing
    var LS = [-0.1, -0.2, -0.3, 0.1, 0.2], WS = [0];
    for (var a = 0; a < LS.length; a++) for (var b = 0; b < WS.length; b++) {
      el.style.letterSpacing = LS[a] + 'px'; el.style.wordSpacing = WS[b] + 'px';
      var t = lines(el);
      if (t.count <= base.count && t.worst < best.worst - 0.3) best = {ls: LS[a], ws: WS[b], worst: t.worst};
    }
    el.style.letterSpacing = best.ls ? best.ls + 'px' : '';
    el.style.wordSpacing = best.ws ? best.ws + 'px' : '';
    if (best.worst > 5) el.style.textAlign = 'left';   // still gappy: a ragged edge looks better than holes
  }
  function run() {
    // measure at the PRINTED width, whatever the size of the browser window
    var hosts = document.querySelectorAll('.smart-justify');
    for (var h = 0; h < hosts.length; h++) hosts[h].style.width = hosts[h].getAttribute('data-print-width') || '';
    var els = document.querySelectorAll('.smart-justify p, .smart-justify li');
    for (var i = 0; i < els.length; i++) if (getComputedStyle(els[i]).textAlign === 'justify' || els[i].style.textAlign) tune(els[i]);
    for (h = 0; h < hosts.length; h++) if (!matchMedia('print').matches) hosts[h].style.width = '';
  }
  window.smartJustify = run;
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', run); else run();
  window.addEventListener('beforeprint', run);
})();
"""


def _page_css(top_bottom: str, sides: str) -> str:
    """Print with no page margin, so the browser has nowhere to print its header and footer (date, title,
    URL, page numbers). The margins are recreated inside the page: side padding on the body, and a spacer
    header/footer row of a table, which the browser repeats on every printed page."""
    return f"""
  @page {{ size: Letter; margin: 0; }}
  table.sheet {{ border-collapse: collapse; width: 100%; }}
  table.sheet td {{ padding: 0; }}
  .space {{ display: none; }}
  @media print {{
    body {{ margin: 0 !important; padding: 0 {sides}; }}   /* keeps its max-width: text width = page - margins */
    .space {{ display: block; height: {top_bottom}; }}
  }}"""


def _spacing_css(spacing: dict | None, look: str | None) -> str:
    """Opens the page up so the text ends at the bottom of page two (app/layout.py, fill_pages). `gap` 0 is about
    the usual spacing."""
    if not spacing:
        return ""
    scale, gap = layout.SPACING_STEPS[spacing["step"]][0], spacing["gap"]
    size = resume_looks.font_size(look) * scale
    extra = spacing.get("tail", 0)
    return f"""body.spaced {{ font-size: {size:.2f}pt; line-height: {layout.LINE_PT * scale * (1 + 0.22 * min(gap, 1)):.3f}pt; }}
  .spaced .resume-summary {{ line-height: inherit; }}
  .spaced .contact {{ font-size: {10 * scale:.2f}pt; }}
  .spaced h2 {{ margin-top: {8 + 10 * min(gap, 3):.2f}pt; margin-bottom: {3.5 + 4 * min(gap, 3):.2f}pt; }}
  .spaced li {{ margin-bottom: {max(0, 0.75 + 4 * gap):.2f}pt; }}
  .spaced p.skill {{ margin-bottom: {2 + 3 * gap:.2f}pt; }}
  .spaced .role {{ margin-bottom: {5 + 7 * gap:.2f}pt; }}
  .spaced .tail li {{ margin-bottom: {max(0, 0.75 + 4 * gap) + extra:.2f}pt; }}
  .spaced .role.tail {{ margin-bottom: {5 + 7 * gap + 2 * extra:.2f}pt; }}
  .spaced h2.tail {{ margin-top: {8 + 10 * min(gap, 3) + 3 * extra:.2f}pt; }}
  .spaced .smart-justify > :last-child, .spaced .role:last-child li:last-child {{ margin-bottom: 0; }}"""


def _sheet(content: str) -> str:
    return ("<table class='sheet'><thead><tr><td><div class='space'></div></td></tr></thead>"
            "<tfoot><tr><td><div class='space'></div></td></tr></tfoot>"
            f"<tbody><tr><td>{content}</td></tr></tbody></table>"
            f"<script>{SMART_JUSTIFY}</script>")


def render_letter(text: str, name: str, contact: dict, job_title: str, company: str,
                  export_url: str | None = None, look: str | None = None) -> str:
    """A cover letter page in the same style as the resume (for printing / uploading as PDF)."""
    contact_line = " | ".join(f"<span>{escape(x)}</span>" for x in [contact.get("email"), contact.get("phone"),
                                                  *[_short_link(u) for u in contact.get("links", [])]] if x)
    paragraphs = "".join(f"<p>{escape(p)}</p>" for p in text.split("\n\n"))
    paragraphs = paragraphs.replace("\n", "<br>")
    toolbar = (f'<div class="toolbar"><a href="{escape(export_url)}">Save cover letter PDF</a>'
               '<button type="button" onclick="window.print()">Print</button></div>') if export_url else ""
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(name)} - Cover letter for {escape(job_title)} at {escape(company)}</title>
<style>
{_page_css("0.8in", "0.8in")}
  body {{ font: 11pt/1.4 "Times New Roman", Times, serif; color:#000; max-width: 6.9in; margin: 24px auto; }}
  h1 {{ font-size: 22pt; margin: 0 0 2px; }} .contact {{ font-size: 10pt; }}
  hr.rule {{ border: 0; border-top: 2.5px solid #000; margin: 4px 0 18px; }}
  {resume_looks.css(look)}
  body {{ font-size: {'11pt' if not look or look.startswith('times/') else '10.2pt'}; line-height: 1.4; }}
  p {{ margin: 0 0 10px; text-align: left; }}
  {_BROWSER_TOOLBAR_CSS}
</style></head><body>
{toolbar}
{_sheet(f'''<div class="smart-justify" data-print-width="6.9in"><div class="head"><h1>{escape(name)}</h1><div class="contact">{contact_line}</div></div><hr class="rule">
{paragraphs}</div>''')}
</body></html>"""
