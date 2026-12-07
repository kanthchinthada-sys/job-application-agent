"""Recognize repeated résumé accomplishments, including wording that only swaps a tool."""

import re
from difflib import SequenceMatcher
from functools import lru_cache

from app import vocabulary

_TOOLS = frozenset(vocabulary.TOOLS)
_REVIEW_LABEL = re.compile(r"^if confirmed:\s*", re.I)
_WORD = re.compile(r"[a-z0-9]+(?:[+#]+)?")
_FILLER = frozenset("""a an the and or for to with of in on through using within across by while from into
                      at as that it its their which was were is are""".split())


@lru_cache(maxsize=4096)
def _parts(text: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Keep the complete wording and a second version without named products or languages."""
    text = _REVIEW_LABEL.sub("", text.strip())
    spans = [(start, end) for start, end, term in vocabulary.find_terms(text) if term in _TOOLS]
    cursor = 0
    pieces = []
    for start, end in spans:
        pieces.append(text[cursor:start])
        cursor = end
    pieces.append(text[cursor:])
    words = tuple(_WORD.findall(text.casefold()))
    work = tuple(word for word in _WORD.findall(" ".join(pieces).casefold()) if word not in _FILLER)
    return words, work


def same_accomplishment(left: str, right: str) -> bool:
    """Use substantial shared workflow wording. A shared tool or generic action verb alone is insufficient."""
    left_words, a = _parts(left)
    right_words, b = _parts(right)
    if left_words and left_words == right_words:
        return True
    if min(len(a), len(b)) < 4:
        return False
    if a == b:
        return True
    left_set, right_set = set(a), set(b)
    shared = len(left_set & right_set)
    return (shared >= 5 and shared / len(left_set | right_set) >= 0.7
            and SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.73)


_ENDINGS = ("ations", "ation", "ating", "ated", "ates", "ings", "ing", "ies", "ed", "es", "s")


def _stem(word: str) -> str:
    for ending in _ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= 4:
            return word[:-len(ending)]
    return word[:-1] if word.endswith("e") and len(word) > 4 else word


@lru_cache(maxsize=4096)
def _content(text: str) -> frozenset[str]:
    return frozenset(_stem(w) for w in _WORD.findall(_REVIEW_LABEL.sub("", text.strip()).casefold()) if w not in _FILLER)


def repeats_point(left: str, right: str) -> bool:
    """Two points under the same employer or project that tell the same work in other words: most of the shorter one
    is already in the longer one. Wider than same_accomplishment, so use it only within one employer or project."""
    if same_accomplishment(left, right):
        return True
    a, b = _content(left), _content(right)
    shared = len(a & b)
    smaller = min(len(a), len(b))
    return (shared >= 6 and shared / smaller >= 0.6) or (shared >= 9 and shared / smaller >= 0.55)


def retells_bullet(sentence: str, bullet: str) -> bool:
    """A summary may draw on the same work as the bullets, but a sentence that adds nothing to one bullet is a repeat."""
    words = _content(sentence)
    shared = len(words & _content(bullet))
    return same_accomplishment(sentence, bullet) or (shared >= 10 and shared / len(words) >= 0.85)


_AWARD = r"(?:awards?|prizes?|medals?|honou?rs?|trophy|trophies)"
_AWARD_WORD = re.compile(rf"\b{_AWARD}\b", re.I)
_AWARD_OPENING = re.compile(r"^(?:was |were |been )?(?:earned|received|won|awarded|recogni[sz]ed|honou?red|named|granted|"
                            r"presented|achieved|recipient|winner)\b", re.I)
_NAMED_AWARD = re.compile(rf"((?:[A-Z][\w&-]*\s+(?:(?:of|for|in|the)\s+)*)+)(?i:{_AWARD})\b")
_AWARD_FILLER = re.compile(rf"^(?:{_AWARD}|q[1-4]|fy\d*|h[12]|\d+(?:st|nd|rd|th)?|s|quarter|year|fiscal|annual|"
                           r"january|february|march|april|may|june|july|august|september|october|november|december|"
                           r"earned|received|won|awarded|recogni[sz]ed|honou?red|named|granted|presented|achieved|"
                           r"recipient|winner|recognition|company|team|both|also|twice|be|been|being|i|my)$", re.I)


def _award_words(text: str, company: str) -> set[str]:
    """The words that tell one award from another: no dates, employer names or words like "award"."""
    own = set(_WORD.findall(company.casefold()))
    return {w for w in _WORD.findall(text.casefold().replace("\u2019", "'"))
            if w not in _FILLER and w not in own and not _AWARD_FILLER.match(w)}


def repeats_recognition(text: str, roles) -> bool:
    """The line only announces an award that a role's Recognition line already prints. A line that names another
    award, or mainly describes work, is kept."""
    if not _AWARD_WORD.search(text) and not _AWARD_OPENING.match(text.strip()):
        return False
    for role in roles:
        if not role.recognition:
            continue
        known = _award_words(role.recognition, role.company)
        names = [_award_words(part, role.company) for part in re.split(r"[;,.|\n]|\band\b", role.recognition)]
        said = _award_words(text, role.company)
        if not any(name and name <= said for name in names):
            continue
        opening = _AWARD_OPENING.match(text.strip())
        body = text.strip()[opening.end():] if opening else text
        if any(_award_words(m.group(1), role.company) - known for m in _NAMED_AWARD.finditer(body)):
            continue
        if len(said - known) <= (5 if opening else 2):
            return True
    return False


def printed_bullets(resume):
    """Include project descriptions rendered as bullet points."""
    from app.resume_render import project_points

    yield from (bullet.text for role in resume.experience for bullet in role.bullets)
    yield from (text for project in resume.projects for text in project_points(project))
    yield from resume.achievements


def ensure_distinct(resume) -> None:
    """Reject a new résumé version when it still contains repeated accomplishments."""
    from app.errors import ConflictError
    from app.resume_render import _sentences

    seen = []
    for text in (*printed_bullets(resume), *_sentences(resume.summary)):
        if any(same_accomplishment(text, previous) for previous in seen):
            raise ConflictError(f'Remove the repeated résumé point before saving: "{text[:90]}"')
        if repeats_recognition(text, resume.experience):
            raise ConflictError(f'This award is already in the Recognition line. Remove it before saving: "{text[:90]}"')
        seen.append(text)
