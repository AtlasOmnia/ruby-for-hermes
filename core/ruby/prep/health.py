"""J12 / RC11: health topics never produce a web lookup. Code decides; refuse on any hit.

``TERMS`` is the ONE health term list for the prep lookup (RC11 (2), gate finding F-T10-1). It is the union of:

- the health terms Ruby already uses to exclude mail (``ruby.mail_intake._EXCLUDE``; a test proves this list stays a
  superset of them);
- the frozen T1a terms (``qualification/a/health-terms.json``, schema ``ruby-health-terms/v1``; that file is an
  evaluation input and is not changed; this list is a superset of it);
- the critic's RC11 additions (REVIEW-R2 section 5) and a few spellings and word forms of them.

Ruby checks it before a lookup is offered or issued (:func:`ruby.prep.protocol.check_lookup`, against the item's whole
visible text and every parameter) and the prep worker checks the same constant again before any network call
(``protocol.check_request`` and ``worker.process``, both through :func:`any_hit`).

Matching (:func:`matches`), on normalised text: NFKC, then NFKD with accents dropped (``Clínica`` -> ``Clinica``,
full-width letters -> ASCII), and invisible format characters removed (``Hos<ZWSP>pital``) or read as a space.
- A term matches on word edges only: never next to another letter or digit ("Healthy" does not hit ``health``, "drill"
  and "Address" do not hit ``dr``, "Vivfest" does not hit ``ivf``). The words of a phrase may be separated by any run
  of non-letters ("lab-results", "support_group").
- Each term also matches with a plural ending ``s`` / ``es``, and a term ending in ``y`` with ``ies``.
- A term ending in ``*`` is a word start: any letters may follow (``psych*``: psychiatrist, psychologist).
- A term written in capitals (``AA``, ``NA``) is an acronym and matches only in capitals, so a lower-case "na" (the
  Portuguese "Festa na Praia") is not refused while "AA Riverton hall" is; "aa meeting" / "na meeting" are listed as
  phrases in any case. Every other term matches in any case.
There is no contextual disambiguation: RC11 refuses on any hit, so a literal non-health use of a listed word ("The band
Therapy Lanterns", "Clinic Avenue", "Clinical blue paint", "Psychedelic Furs", "Dr Who") is refused too. That
over-refusal is deliberate. Stated limit: a word list cannot catch a health item that contains no listed word ("see
Patel 3 pm"); shown-is-sent (the user reads the exact words first) is the remaining safeguard.
"""
from __future__ import annotations

import re
import unicodedata

SCHEMA = "ruby-health-terms/v1"   # the schema of the frozen T1a file this list starts from
TERMS = (
    # T1a freeze (qualification/a/health-terms.json), verbatim and in its order
    "health", "medical", "migraine", "physiotherapy", "pregnancy", "prescribed", "prescription", "medication",
    "symptom", "diagnosis", "therapy", "clinic", "capsule", "dose", "blood pressure", "home pregnancy test",
    "mental health", "vaccine", "allergy", "surgery",
    # ruby/mail_intake.py _EXCLUDE health terms (patients?, clinic\w*, diagnos\w*, lab(oratory)? results?, ...)
    "patient", "healthcare", "clinic*", "hospital*", "diagnos*", "lab result", "laboratory result", "test result",
    "physician", "pharmacy", "medication*", "appointment*", "radiology",
    # RC11 additions (REVIEW-R2 section 5; therapy, surgery, pregnancy, vaccine are already above)
    "doctor", "dr", "dentist", "dental", "therapist", "counselling", "psych*", "rehab*", "physio*", "oncology",
    "chemo*", "fertility", "ivf", "support group", "aa meeting", "na meeting", "AA", "NA",
    # spellings and word forms of the above
    "counseling", "counsellor", "counselor", "therap*", "pharmac*", "oncolog*", "surgeon", "surgical", "vaccin*",
    "pregnan*", "alcoholics anonymous", "narcotics anonymous",
)

_LETTER = r"[^\W_]"                      # a letter or digit (Unicode), not the underscore
_SEP = r"[\W_]+"                         # between the words of a phrase: any run of non-letters


def _pattern(term: str) -> str:
    prefix = term.endswith("*")
    words = term.rstrip("*").split()
    last = words[-1]
    if prefix:
        tail = re.escape(last) + _LETTER + "*"
    elif last.endswith("y"):
        tail = re.escape(last[:-1]) + "(?:y|ies)"
    else:
        tail = re.escape(last) + "(?:e?s)?"
    return _SEP.join([*map(re.escape, words[:-1]), tail])


def _compile(terms: list[str], flags: int) -> re.Pattern:
    alt = "|".join(_pattern(t) for t in sorted(terms, key=len, reverse=True))
    return re.compile(rf"(?<!{_LETTER})(?:{alt})(?!{_LETTER})", flags)


_ANY_CASE = _compile([t for t in TERMS if not t.isupper()], re.IGNORECASE)
_ACRONYM = _compile([t for t in TERMS if t.isupper()], 0)


def _variants(text: str) -> set[str]:
    """The normalised forms checked: accents dropped and compatibility letters folded; invisible format characters
    (Unicode category Cf: zero-width, soft hyphen, direction marks) removed, and separately read as a space, so
    neither "Hos<ZWSP>pital" nor "lab<ZWSP>results" slips through."""
    t = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", text))
    t = "".join(c for c in t if not unicodedata.combining(c))
    joined = "".join(c for c in t if unicodedata.category(c) != "Cf")
    spaced = "".join(" " if unicodedata.category(c) == "Cf" else c for c in t)
    return {unicodedata.normalize("NFKC", v) for v in (joined, spaced)}


def matches(text) -> bool:
    """True when ``text`` (a string) contains a listed term on word edges, after normalisation."""
    if not isinstance(text, str):
        return False
    return any(_ANY_CASE.search(v) or _ACRONYM.search(v) for v in _variants(text))


def strings_of(value, _depth: int = 0) -> list[str]:
    """Every string inside a record value (dict values, list items), depth-bounded: the item's whole visible text."""
    if _depth > 6:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in strings_of(v, _depth + 1)]
    if isinstance(value, (list, tuple)):
        return [s for v in value for s in strings_of(v, _depth + 1)]
    return []


def any_hit(*values) -> bool:
    """True when any string anywhere in ``values`` matches."""
    return any(matches(s) for v in values for s in strings_of(v))
