"""Each user's own résumé format: same sections, same words, same reading order, a different look on paper.

Black on white only: formats differ by typeface, name header, section headings, bullets, employer lines and skill lines.
A format is one choice per axis. Formats are numbered so that any five consecutive numbers differ on every axis but the
bullets (there are only four plain bullet styles): the choice on each axis is ``number % size``. Accounts of one
installation get consecutive numbers, counted from a random start, so friends who each run their own copy don't all
begin with the same format. An account gets its number when it is created and keeps it. There are 280 formats.

The first choice of each axis is the app's original design (format 0), which résumés saved before formats existed keep.

Rules for a new choice: CSS only (parsers must read the same text in the same order), black lines and no fills or
shading, text of 10pt or more, standard bullets, the same text width, and hardly more height than the original
(tests/e2e/test_resume_looks.py checks this in Chromium)."""

import secrets
import sqlite3
from math import lcm

# font stack, size, and how many characters fit a line compared with Times New Roman at 10.5pt. All share one line height.
FONTS = {
    "times": ('"Times New Roman", "Liberation Serif", Times, serif', "10.5pt", 1.0),
    "arial": ('Arial, "Liberation Sans", Helvetica, sans-serif', "10pt", 0.95),
    "georgia": ('Georgia, Gelasio, C059, "Liberation Serif", serif', "10pt", 0.95),
    "trebuchet": ('"Trebuchet MS", Carlito, "Liberation Sans", sans-serif', "10pt", 0.93),
    "palatino": ('Palatino, "Palatino Linotype", P052, "Book Antiqua", serif', "10pt", 0.95),
}

HEADERS = {
    "classic": "",
    "center": """
  .head { text-align: center; } h1 { font-size: 24pt; }
  hr.rule { border-top-width: 1px; margin: 3px 0 10px; }""",
    "split": """
  .head { display: flex; justify-content: space-between; align-items: flex-end; gap: 20px; }
  h1 { font-size: 23pt; line-height: 1.1; flex-shrink: 0; max-width: 60%; margin: 0; }
  .head .contact { text-align: right; margin-bottom: 2px; } .contact span { white-space: nowrap; }
  hr.rule { border-top-width: 1.5px; margin: 5px 0 11px; }""",
    "frame": """
  .head { border: 1.5px solid #000; outline: .5px solid #000; outline-offset: 2px; text-align: center;
          padding: 4px 10px 6px; margin: 3px 3px 12px; }
  h1 { font-size: 21pt; } .head .contact { margin: 0; } hr.rule { display: none; }""",
    "stripe": """
  .head { border-top: 6px solid #000; padding-top: 5px; } h1 { font-size: 22pt; font-weight: normal; }
  hr.rule { border-top: 1px dashed #000; margin: 3px 0 10px; }""",
    "double": """
  .head { text-align: center; border: double #000; border-width: 3px 0; padding: 4px 0 5px; margin-bottom: 12px; }
  h1 { font-size: 22pt; font-weight: normal; } .head .contact { margin: 0; } hr.rule { display: none; }""",
    "bar": """
  .head { border-left: 8px solid #000; padding-left: 13px; margin-bottom: 12px; }
  h1 { font-size: 24pt; } .head .contact { margin: 0; } hr.rule { display: none; }""",
}

HEADINGS = {
    "plain": "",
    "underline": "h2 { border-bottom: 1px solid #000; padding-bottom: 1px; margin: 10px 0 5px; }",
    "center": "h2 { text-align: center; border: solid #000; border-width: .75px 0; padding: 1px 0; margin: 10px 0 5px; }",
    "line": """h2 { text-transform: none; font-size: 12pt; line-height: 1.15; display: flex; align-items: center; gap: 9px; }
  h2::after { content: ""; flex: 1; border-top: 1.5px solid #000; }""",
    "side": """h2 { text-transform: none; font-size: 12.5pt; line-height: 1.1; border-left: 5px solid #000;
       padding-left: 8px; }""",
    "flank": """h2 { font-size: 10.5pt; display: flex; align-items: center; gap: 12px; }
  h2::before, h2::after { content: ""; flex: 1; border-top: 3px double #000; }""",
    "over": "h2 { border-top: 2px solid #000; padding-top: 2px; margin: 10px 0 4px; }",
    "twin": """h2 { text-transform: none; font-size: 12pt; line-height: 1.15; border-bottom: 3px double #000;
       padding-bottom: 1px; margin: 9px 0 5px; }""",
}

BULLETS = {"disc": "disc", "dash": '"–  "', "square": "square", "circle": "circle"}

# the employer line (employer and dates), then the title
ROLES = {
    "classic": "",
    "light": ".line .when, .title b { font-weight: normal; }",
    "rail": """.role { border-left: 1.5px solid #000; padding-left: 8px; margin-left: -9.5px; }
  .title b { font-style: italic; }""",
    "dotted": ".line { border-bottom: 1px dotted #000; padding-bottom: 1px; }",
    "italic": ".line .when, .title b { font-weight: normal; font-style: italic; }",
}

SKILLS = {
    "plain": "",
    "ruled": "p.skill:not(:last-child) { border-bottom: .5px solid #000; }",
    "box": ".skills { border: .75px solid #000; margin: 0 -8px; padding: 4px 7.25px 2px; }",
    "italic": "p.skill b { font-weight: normal; font-style: italic; }",
    "rail": """.skills { border-left: 2px solid #000; padding-left: 8px; margin-left: -10px; }
  p.skill b { font-style: italic; }""",
}

AXES = [FONTS, HEADERS, HEADINGS, BULLETS, ROLES, SKILLS]
COUNT = lcm(*(len(a) for a in AXES))


def at(number: int) -> str:
    """The look with this number, as its choices joined by "/": kept readable in the saved résumé, and still right if
    choices are added later."""
    return "/".join(list(axis)[number % len(axis)] for axis in AXES)


CLASSIC = at(0)


def _choices(look: str | None) -> list[str]:
    """One valid choice per axis. What no longer exists falls back to the original choice."""
    names = (look or CLASSIC).split("/")
    if len(names) == 7:                     # the first formats also had a colour: they print in black now
        del names[3]
    names += [""] * (len(AXES) - len(names))
    return [name if name in axis else next(iter(axis)) for name, axis in zip(names, AXES)]


def line_width(look: str | None) -> float:
    """How much of the original line length (in characters) fits a line of this format."""
    return FONTS[_choices(look)[0]][2]


def font_size(look: str | None) -> float:
    return float(FONTS[_choices(look)[0]][1].removesuffix("pt"))


def css(look: str | None) -> str:
    """Overrides for the original style sheet."""
    choices = _choices(look)
    if "/".join(choices) == CLASSIC:
        return ""
    font, header, heading, bullet, role, skill = choices
    family, size, _ = FONTS[font]
    return f"""
  body {{ font-family: {family}; font-size: {size}; line-height: 13.125pt; }}
  .compact {{ line-height: 12.18pt; }} .compact .resume-summary {{ line-height: 13.125pt; }}
  .contact {{ font-size: 10pt; }} h1 {{ line-height: 1.2; }}
  ul {{ list-style-type: {BULLETS[bullet]}; }} li::marker {{ font-weight: bold; }}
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
