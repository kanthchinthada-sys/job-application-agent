"""The freelance résumé: the same tailored résumé with nothing on it to contact you by, for proposals on sites such as
Upwork that don't allow contact details before a contract starts.

It is its own document kind with its own versions, so an application to an employer never picks it up by mistake.
"""

import re

from app.errors import ConflictError
from app.tailoring import TailoredResume, resume_plain_text

KIND = "freelance_resume"
RESUME_KINDS = ("resume", KIND)

_CONTACT = re.compile(r"""
    [\w.+-]+@[\w-]+(?:\.[\w-]+)+                                                      # email
  | (?:https?://|www\.)[^\s,;)]*[^\s,;).]                                             # web address
  | (?<![\w.])(?:[\w-]+\.)*(?:linkedin|github|gitlab|bitbucket)\.(?:com|io|org)(?:/[^\s,;)]*[^\s,;).])?
  | (?<![\w.])\+\d{10,14}(?!\w)                                                       # phone
  | (?<![\w.])(?:\+?\d{1,3}[ .-]?)?(?:\(\d{3}\)[ .-]?|\d{3}[ .-])\d{3}[ .-]\d{4}(?!\w)
""", re.X | re.I)


def _private(profile) -> list[str]:
    """Your own details exactly as you saved them, longest first (they may not look like a usual phone or link)."""
    c = profile.contact
    links = [re.sub(r"^https?://(www\.)?", "", str(link)).rstrip("/") for link in c.links]
    return sorted((x for x in [c.email, c.phone, c.address, *links] if x), key=len, reverse=True)


def _clean(text: str | None, private: list[str]) -> str | None:
    if not text:
        return text
    out = _CONTACT.sub("", text)
    for value in private:
        out = re.sub(re.escape(value), "", out, flags=re.I)
    if out == text:
        return text
    out = re.sub(r"\(\s*\)|\[\s*\]", "", out)
    return re.sub(r"\s+([,.;:)])", r"\1", " ".join(out.split())).strip(" |")


def profile_without_contact(profile):
    """A copy of the profile to write from, so contact details can't reach the résumé (or the AI) at all."""
    private = _private(profile)

    def texts(values):
        return [t for t in (_clean(v, private) for v in values) if t]

    return profile.model_copy(deep=True, update={
        "contact": type(profile.contact)(),
        "headline": _clean(profile.headline, private) or None,
        "summary": _clean(profile.summary, private) or None,
        "achievements": texts(profile.achievements),
        "certifications": texts(profile.certifications),
        "experience": [e.model_copy(update={"highlights": texts(e.highlights),
                                            "recognition": _clean(e.recognition, private) or None})
                       for e in profile.experience],
        "projects": [p.model_copy(update={"link": None, "highlights": texts(p.highlights),
                                          "description": _clean(p.description, private) or p.name})
                     for p in profile.projects],
        "experience_bank": [r.model_copy(update={"text": text}) for r in profile.experience_bank
                            if (text := _clean(r.text, private))],
    })


def ensure_no_contact(resume: TailoredResume, profile) -> None:
    """Before a version is saved: no contact line, no project links, and nothing typed into the text either."""
    resume.contact = {}
    for project in resume.projects:
        project["link"] = None
    text = "\n".join([resume_plain_text(resume), *resume.achievements, *(r.recognition or "" for r in resume.experience),
                      *(str(p.get("description") or "") for p in resume.projects)])
    found = [m.group(0) for m in _CONTACT.finditer(text)]
    found += [v for v in _private(profile) if v.casefold() in text.casefold() and v not in found]
    if found:
        raise ConflictError("A freelance résumé can't show contact details. Remove: " + ", ".join(dict.fromkeys(found)))
