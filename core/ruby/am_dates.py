"""Repair weekday labels in generated English prose; never move the stated date.

Callers supply Ruby's local wall clock, not the host's date or the UTC tick date.
"""
import re
from datetime import date, datetime

_DAYS = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()
_MONTHS = "January February March April May June July August September October November December".split()
_MONTH_NUMBER = {name[:3].lower(): i for i, name in enumerate(_MONTHS, 1)}
_DAY = r"(?:Mon(?:day)?|Tue(?:s|sday)?|Wed(?:nesday)?|Thu(?:r|rs|rsday)?|Fri(?:day)?|Sat(?:urday)?|Sun(?:day)?)"
_MONTH = "|".join(_MONTHS + [name[:3] for name in _MONTHS] + ["Sept"])
_NAMED = rf"(?:{_MONTH})\.? +[0-9]{{1,2}}(?:st|nd|rd|th)?(?:,? +[0-9]{{4}})?"
_DATE = rf"(?:[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}|{_NAMED})\b"
_PAIR = re.compile(rf"\b(?:(?P<before>{_DAY})\.?[,]? +\(?(?P<after_date>{_DATE})|"
                   rf"(?P<before_date>{_DATE}) +\((?P<after>{_DAY})\.?\))", re.I)
_DEADLINE = re.compile(rf"\b(?P<day>{_DAY})(?:['’]s)? +(?:deadline|cutoff|due date)\b", re.I)
_BY = re.compile(rf"\b(?:by|before|due) +(?P<day>{_DAY})\b", re.I)


def _weekday(value: str, now: datetime) -> str | None:
    try:
        if value[0].isdigit():
            return _DAYS[date.fromisoformat(value).weekday()]
        month = _MONTH_NUMBER[value[:3].lower()]
        day, *years = map(int, re.findall(r"[0-9]+", value))
        # Pick the nearby year before validating, so an invalid Feb 29 never
        # silently jumps to a different (leap) year.
        year = now.year
        if years:
            year = years[0]
        elif month - now.month > 6:
            year -= 1
        elif now.month - month > 6:
            year += 1
        return _DAYS[date(year, month, day).weekday()]
    except ValueError:
        return None


def _label(original: str, actual: str) -> str:
    if original[:3].lower() == actual[:3].lower():
        return original
    name = actual[:3] if len(original) <= 5 else actual
    return name.upper() if original.isupper() else name.lower() if original.islower() else name


def _linked(text: str, before_pair: str, wrong: str, actual: str) -> str:
    """Only repair explicit deadline echoes or a reference to the same task."""
    # Compare the entire anchored task, retaining qualifiers, numbers and actions.
    # A shared ending (e.g. two different renewal forms) is not an identity.
    subject = re.split(r"[.!?;]", before_pair)[-1].casefold().strip(" ,:")
    subject = re.sub(r" (?:is due|due|by|before)$", "", subject)
    action = r"(?:finish|complete|do|pay|submit|file|send)"
    reminder = r"(?:keep|remember|note)"

    def replace(match: re.Match) -> str:
        if match["day"][:3].lower() != wrong[:3].lower():
            return match[0]
        # A weekday alone never links a second task. Only carry a correction
        # into an immediate echo or an explicit repetition of the subject.
        lead = match.string[:match.start()].casefold().strip(" \t\n.,;:—–-")
        echo = (re.fullmatch(rf"{reminder}(?: the)?", lead) if match.re is _DEADLINE
                else re.fullmatch(rf"{action} (?:it|this|that)", lead))
        prefix = reminder if match.re is _DEADLINE else action
        linked = (len(subject.split()) >= 2 and
                  (lead == subject or re.sub(rf"^{prefix} (?:the )?", "", lead) == subject))
        if not echo and not linked:
            return match[0]
        start, end = match.span("day")
        return match.string[match.start():start] + _label(match["day"], actual) + match.string[end:match.end()]

    return _BY.sub(replace, _DEADLINE.sub(replace, text))


def _repair(text: str, now: datetime, context: str = "") -> str:
    pairs = list(_PAIR.finditer(text))
    # Work backwards so the original match offsets stay valid. Only a unique
    # date can support an indirect reference; never replace weekdays globally.
    source = text if pairs else context
    unique = len(re.findall(_DATE, source, re.I)) == 1
    if not pairs and (not unique or re.search(_DATE, text, re.I)):
        return text
    for pair in reversed(pairs or list(_PAIR.finditer(context))):
        day = "before" if pair["before"] else "after"
        actual = _weekday(pair["after_date"] or pair["before_date"], now)
        if not actual or pair[day][:3].lower() == actual[:3].lower():
            continue
        if not pairs:
            return _linked(text, context[:pair.start()], pair[day], actual)
        if unique:
            text = text[:pair.end()] + _linked(text[pair.end():], source[:pair.start()], pair[day], actual)
        start, end = pair.span(day)
        text = text[:start] + _label(pair[day], actual) + text[end:]
    return text


def correct(text: str, now: datetime) -> str:
    return _repair(text, now)


def suggestion(text: str, now: datetime, slid: list[str]) -> str:
    return _repair(text, now, slid[0] if len(slid) == 1 else "")