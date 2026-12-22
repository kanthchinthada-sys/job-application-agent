"""Each user's own résumé design: same sections, same words, same reading order, a different look on paper.

A look is one choice per axis (typeface, header, section headings, colour, bullets, employer lines, skill lines). Looks
are numbered so that any five consecutive numbers differ on EVERY axis: the choice on each axis is ``number % size`` and
no axis has fewer than five choices. Accounts of one installation get consecutive numbers, counted from a random start,
so friends who each run their own copy don't all begin with the same design. There are 2,520 looks.

The first choice of each axis is the app's original design (look 0), which résumés saved before looks existed keep.

Rules for a new choice: CSS only (parsers must read the same text in the same order), text on white in a dark colour,
no more height than the original, and the same text width, so the page fitting holds for every look
(tests/e2e/test_resume_looks.py checks all of this in Chromium)."""

import secrets
import sqlite3
from math import lcm

# (font stack, size): sized so a line holds as many characters as Times New Roman at 10.5pt. The line height is the same
# for all of them.
FONTS = {
    "times": ('"Times New Roman", "Liberation Serif", Times, serif', "10.5pt"),
    "arial": ('Arial, "Liberation Sans", Helvetica, sans-serif', "9.5pt"),
    "georgia": ('Georgia, Gelasio, C059, "Liberation Serif", serif', "9.5pt"),
    "trebuchet": ('"Trebuchet MS", Carlito, "Liberation Sans", sans-serif', "9.3pt"),
    "palatino": ('Palatino, "Palatino Linotype", P052, "Book Antiqua", serif', "9.5pt"),
}

BULLETS = {"disc": "disc", "dash": '"–  "', "square": "square", "circle": "circle", "arrow": '"►  "', "box": '"□  "'}

HEADERS = {
    "classic": "",
    "center": """
  .head { text-align: center; } h1 { font-size: 24pt; }
  hr.rule { border-top: 1px solid var(--c); margin: 3px 0 10px; }""",
    "banner": """
  .head { background: var(--c); color: #fff; padding: 7px 14px 8px; margin-bottom: 11px; }
  .head h1 { color: #fff; font-size: 22pt; } .head .contact { margin: 0; } hr.rule { display: none; }""",
    "split": """
  .head { display: flex; justify-content: space-between; align-items: flex-end; gap: 20px; }
  h1 { font-size: 23pt; line-height: 1.1; flex-shrink: 0; max-width: 60%; margin: 0; }
  .head .contact { text-align: right; margin-bottom: 2px; } .contact span { white-space: nowrap; }
  hr.rule { border-top: 1.5px solid var(--c); margin: 5px 0 11px; }""",
    "bar": """
  .head { border-left: 9px solid var(--c); padding-left: 13px; margin-bottom: 12px; }
  h1 { font-size: 24pt; } .head .contact { margin: 0; } hr.rule { display: none; }""",
    "frame": """
  .head { border: 1.5px solid var(--c); outline: .5px solid var(--c); outline-offset: 2px; text-align: center;
          padding: 4px 10px 6px; margin: 3px 3px 12px; }
  h1 { font-size: 21pt; } .head .contact { margin: 0; } hr.rule { display: none; }""",
    "stripe": """
  .head { border-top: 7px solid var(--c); padding-top: 5px; } h1 { font-size: 22pt; font-weight: normal; }
  hr.rule { border-top: 1px dashed var(--c); margin: 3px 0 10px; }""",
}

HEADINGS = {
    "plain": "",
    "underline": "h2 { border-bottom: 1px solid var(--c); padding-bottom: 1px; margin: 10px 0 5px; }",
    "tint": "h2 { background: var(--tint); border-left: 4px solid var(--c); padding: 1px 7px; margin: 10px 0 5px; }",
    "line": """h2 { text-transform: none; font-size: 12pt; line-height: 1.15; display: flex; align-items: center; gap: 9px; }
  h2::after { content: ""; flex: 1; border-top: 1.5px solid var(--c); }""",
    "solid": "h2 { background: var(--c); color: #fff; padding: 1px 9px; margin: 10px 0 5px; }",
    "center": """h2 { text-align: center; border: solid var(--c); border-width: .75px 0; padding: 1px 0; margin: 10px 0 5px; }""",
    "side": """h2 { text-transform: none; font-size: 12.5pt; line-height: 1.1; border-left: 6px solid var(--c);
       padding-left: 8px; }""",
    "flank": """h2 { font-size: 10.5pt; display: flex; align-items: center; gap: 12px; }
  h2::before, h2::after { content: ""; flex: 1; border-top: 3px double var(--c); }""",
}

COLOURS = {"black": "#000000", "navy": "#1b365d", "burgundy": "#6b1d2e", "forest": "#1e4d38", "plum": "#4a2c63",
           "teal": "#0d4a57", "brown": "#5a3818", "slate": "#36454f", "royal": "#223a94"}

# the employer line (employer and dates), then the title
ROLES = {
    "classic": "",
    "colour": ".line b, .line span { color: var(--c); } .line .when { font-weight: normal; } .title b { font-weight: normal; }",
    "rail": """.role { border-left: 2px solid var(--c); padding-left: 8px; margin-left: -10px; }
  .title b { font-style: italic; }""",
    "dotted": ".line { border-bottom: 1px dotted var(--c); } .title b { color: var(--c); }",
    "italic": ".line .when, .title b { font-weight: normal; font-style: italic; }",
}

SKILLS = {
    "plain": "",
    "ruled": "p.skill:not(:last-child) { border-bottom: .5px solid #b5b5b5; } p.skill b { color: var(--c); }",
    "panel": ".skills { background: var(--tint); margin: 0 -8px; padding: 4px 8px 2px; }",
    "colour": "p.skill b { color: var(--c); }",
    "rail": """.skills { border-left: 3px solid var(--c); padding-left: 8px; margin-left: -11px; }
  p.skill b { font-style: italic; }""",
}

AXES = [FONTS, HEADERS, HEADINGS, COLOURS, BULLETS, ROLES, SKILLS]
COUNT = lcm(*(len(a) for a in AXES))


def at(number: int) -> str:
    """The look with this number, as its choices joined by "/": kept readable in the saved résumé, and still right if
    choices are added later."""
    return "/".join(list(axis)[number % len(axis)] for axis in AXES)


CLASSIC = at(0)


def css(look: str | None) -> str:
    """Overrides for the original style sheet. Unknown choices fall back to the original one."""
    names = (look or CLASSIC).split("/")
    names += [""] * (len(AXES) - len(names))
    font, header, heading, colour, bullet, role, skill = (
        name if name in axis else next(iter(axis)) for name, axis in zip(names, AXES))
    if "/".join((font, header, heading, colour, bullet, role, skill)) == CLASSIC:
        return ""
    family, size = FONTS[font]
    c = COLOURS[colour]
    return f"""
  :root {{ --c: {c}; --tint: {'#efefef' if colour == 'black' else c + '17'}; }}
  body {{ font-family: {family}; font-size: {size}; line-height: 13.125pt; }}
  .compact {{ line-height: 12.18pt; }} .compact .resume-summary {{ line-height: 13.125pt; }}
  .contact {{ font-size: calc({size} - .4pt); }}
  h1, h2 {{ color: var(--c); }} h1 {{ line-height: 1.2; }} hr.rule {{ border-top-color: var(--c); }}
  .smart-justify * {{ -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
  ul {{ list-style-type: {BULLETS[bullet]}; }} li::marker {{ color: var(--c); font-weight: bold; }}
  {HEADERS[header]}
  {HEADINGS[heading]}
  {ROLES[role]}
  {SKILLS[skill]}"""


# --- whose look is it ---------------------------------------------------------------------------------------------

def ensure(conn: sqlite3.Connection) -> None:
    """A workspace starts with a random look."""
    conn.execute("INSERT OR IGNORE INTO resume_look (id, number) VALUES (1, ?)", (random_start(),))


def random_start() -> int:
    return 1 + secrets.randbelow(COUNT - 1)            # any look but the original one


def assign(conn: sqlite3.Connection, number: int) -> None:
    conn.execute("INSERT INTO resume_look (id, number) VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET number = excluded.number",
                 (number % COUNT,))


def current(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT number FROM resume_look WHERE id = 1").fetchone()
    return at(row[0]) if row else CLASSIC


def for_letter(conn: sqlite3.Connection, application_id: int) -> str | None:
    """A cover letter matches the résumé it goes with: the newest one of the same application."""
    import json
    row = conn.execute("SELECT content FROM documents WHERE application_id = ? AND kind = 'resume' "
                       "ORDER BY version DESC LIMIT 1", (application_id,)).fetchone()
    if row is None:
        return current(conn)
    try:
        return json.loads(row[0]).get("look")
    except (ValueError, AttributeError):
        return None
