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
        seen.append(text)
