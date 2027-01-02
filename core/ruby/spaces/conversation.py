"""Ordinary sentences about Ruby Spaces: a public parser and the private resolver.

``parse`` and ``validate`` are pure: they see no Space, so chat may call them. ``parse`` returns a complete intent only
when the words alone settle it, otherwise ``{"action": "ask", "text": ...}`` for the signed-in side to read again.
``resolve`` runs for the signed-in owner. It reaches Spaces only through ``service.handle`` and never confirms: a change
comes back as a review, and anything that fits several Spaces, entries or fields as choices, never as a guess.

Quoting a name takes it literally. Every refusal is ``ValueError`` with one fixed code: ``invalid_intent``, ``limit``,
``secret``, ``unsupported``, ``ambiguous``, ``forbidden``, ``not_found``, ``row_not_found``, ``unknown_field``,
``invalid_values``, ``stale``, ``no_change``, or a code of :mod:`ruby.spaces.service` or :mod:`ruby.spaces.builder`.
"""
from __future__ import annotations

import importlib
import json
import math
import re
from datetime import date, datetime

from .. import secrets
from . import builder, schema
from .contract import CONTRACT, Context

MAX_TEXT, MAX_CHOICES = builder.MAX_REQUEST, 20
FOCUS = {"top": "Daily top headlines", "ai_only": "AI only", "ai_startups": "AI and startups focus",
         "gadgets": "Big Tech, gadgets and deals"}
NEWS_TITLE = "Tech News"
#: action: (keys it needs, keys it may have)
_SHAPES = {"ask": ({"text"}, set()), "list": (set(), set()), "open": (set(), {"target"}), "create": ({"text"}, set()),
           "redesign": ({"target", "text"}, set()), "add": ({"target", "values"}, set()),
           "update": ({"target", "row", "values"}, set()), "remove": ({"target", "row"}, set()),
           "undo": ({"target"}, set()), "news": (set(), {"focus"}), "chart": ({"target", "text"}, set())}
_LIMITS = {"target": schema.MAX_TITLE, "row": schema.MAX_TEXT, "text": MAX_TEXT}

_ROW_ID = re.compile(r"rec_[0-9a-f]{12}")
_MARK = re.compile("[\ue000-\uf8ff]")       # one character stands for each quoted name while a sentence is taken apart
_LEAD = re.compile(r"(?:(?:hey|hi|hello|ok|okay|ruby|please|now|also|just|(?:can|could|would|will) you|help me|let['’]?s|"
                   r"i (?:want|need|would like)(?: you)?(?: to)?|i['’]d like(?: you)?(?: to)?)[ ,]+)+", re.I)
_TRAIL = re.compile(r"(?:[\s.!?,]|(?<=[\s,])(?:please|thanks|thank you)(?!\w))+$", re.I)
_ARTICLE = re.compile(r"(?:(?:an?|the|my|our|some)\s+)+", re.I)
_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?"
_PERIODS = {"day": "Daily", "week": "Weekly", "month": "Monthly", "mo": "Monthly", "quarter": "Quarterly",
            "year": "Yearly", "yr": "Yearly", "daily": "Daily", "weekly": "Weekly", "monthly": "Monthly",
            "quarterly": "Quarterly", "yearly": "Yearly", "annually": "Yearly", "annual": "Yearly"}
_PER = (r"(?:(?:billed|paid|charged)\s+)?(?:(?:an?|per|each|every)\s+|/\s*)?"
        r"(?P<per>month|mo|year|yr|week|day|quarter|(?:month|year|week|quarter|annual)ly|daily)")
_MONEY = re.compile(rf"(?:(?P<label>\D+?)(?:\s*[:=]|\s+(?:is|to|of|at))?\s+)??(?:(?:at|for)\s+)?(?P<sign>\$\s?)?(?P<n>{_NUMBER})"
                    rf"(?P<unit>\s*(?:dollars|usd|bucks))?(?:\s*{_PER})?", re.I)
_LABELLED = re.compile(r"(.+?)(?:\s*[=:]\s+|\s*=\s*|\s+(?:is|to)\s+)(.+)", re.I)
_CUT = r"\s+with\s+|\s+(?:at|for|costing)\s+(?=\$?\d)|\s*[,;:]\s+|\s+(?=\$\d)"      # where a name ends, details start
_LONG_DATE = re.compile(r"\b([A-Z][a-z]{2,8})\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})\b", re.I)
_VIEW = re.compile(r"(?:(?:.+\s)?(?:fields?|columns?)|(?:(?:an?|the|another|new)\s+)+(?:board|kanban|checklist|table|form|"
                   r"quiz|counter|scoreboard|progress(?: bar)?|summary|total|chart|graph))"
                   r"(?:\s+(?:of|for|by|per|called|named)\s.+|\s*\(.+\)|:\s.+)?|total of .+", re.I)
_CHART = re.compile(r"(?:(?:add|show|make|create|draw|include|build|give|put)\s+(?:me\s+)?)?(?:(?:an?|the|another|new)\s+)*"
                    r"(?:(?P<style>\S+)\s+)?(?:chart|graph)\s+(?:of|for|showing)\s+(?P<what>.+)", re.I)
_CHART_LAST = re.compile(r"(?:add|show|include|put)\s+(?:me\s+)?(?:(?:an?|the|another|new)\s+)*"      # "add a cost chart"
                         r"(?P<what>(?:(?!with\s)\S+\s+){0,4}?)(?:chart|graph)(?P<by>\s+(?:by|per)\s.+)?", re.I)
_CREATE = re.compile(r"(?:create|make|build|set ?up|start|design|draft|give me|keep track of|track|organi[sz]e|manage|log|"
                     r"record|an?|new|another)\s", re.I)
_AI = r"(?:ai|a\.i|artificial intelligence)\b"
_NEWS_OF = rf"\b(?:{_AI}|(?:tech|technology|startups?|gadgets?)\b)"
_NEWS = re.compile(rf"{_NEWS_OF}.*\b(?:news|headlines)\b|\b(?:news|headlines)\b.*{_NEWS_OF}", re.I)
_NEWS_ASK = re.compile(rf"{_CREATE.pattern}|(?:follow|keep up with|monitor)\s|(?:(?:change|set|switch|focus|adjust|"
                       rf"customi[sz]e)\s+)?(?:my\s+|the\s+)?tech news\b"
                       rf"|(?:my\s+|the\s+)?{_AI}\.?[ -](?:only )?(?:tech )?(?:news|headlines)\b"
                       rf"|(?:i\s+)?(?:only|just)\s+(?:want\s+|need\s+)?{_NEWS_OF}", re.I)
_NEWS_ABOUT = {"top": r"(?:top|general|main|biggest)\b", "gadgets": r"(?:gadgets?|big tech|deals|devices|hardware)\b",
               "ai": _AI, "startups": r"(?:startups?|funding)\b"}
_TOPIC = f"(?:{'|'.join(_NEWS_ABOUT.values())})"
#: What a request names only to leave it out: "not startups or funding", "switch from AI and startups to".
_NEWS_LESS = re.compile(rf"\b(?:no|not|without|excluding|except|instead of|rather than)\s+(?:(?:any|the|about|general)\s+)*"
                        rf"{_TOPIC}(?:(?:,?\s+(?:or|and)\s+|\s+){_TOPIC})*"
                        r"|^(?:change|set|switch)\s.*?\sfrom\s.+?\sto\s", re.I)
#: "top AI news" and "headlines, specifically AI" are about AI, not about everything.
_NEWS_AI = re.compile(rf"\b(?:top|main|biggest|only|just|specifically|exclusively|strictly)\s+(?:(?:about|on|for)\s+)?{_AI}"
                      rf"|\b{_AI}[\s-]+(?:(?:news|headlines)\s+)?(?:only|specifically|exclusively)\b", re.I)


class _Choice(Exception):
    """Leaves the resolver with ``(label, intent)`` pairs for the owner to pick from."""

    def __init__(self, question: str, pairs: list):
        super().__init__("choose")
        self.question, self.pairs = question, pairs


# ---------- intents ----------

def _text(value, most: int) -> str:
    if type(value) is not str or not value.strip():
        raise ValueError("invalid_intent")
    value = value.strip()
    if len(value) > most:
        raise ValueError("limit")
    if not schema.inert(re.sub(r"[\r\n\t]", " ", value)):       # markup, addresses, hidden characters
        raise ValueError("unsupported")
    if secrets.contains(value):
        raise ValueError("secret")
    return value


def _value(label: str, value, clearing: bool):
    kind = type(value)
    if kind is str:
        value = _text(value, schema.MAX_NOTE)
        if secrets.contains(f"{label}: {value}"):
            raise ValueError("secret")
    elif not (kind is bool or kind in (int, float) and math.isfinite(value) and abs(value) <= schema.MAX_NUMBER
              or value is None and clearing):
        raise ValueError("invalid_intent")
    return value


def validate(intent: dict) -> dict:
    """The intent as a fresh, normalized copy with exactly the keys its action uses."""
    action = intent.get("action") if type(intent) is dict else None
    if type(action) is not str or action not in _SHAPES:
        raise ValueError("invalid_intent")
    required, optional = _SHAPES[action]
    if not required <= intent.keys() - {"action"} <= required | optional:
        raise ValueError("invalid_intent")
    out = {"action": action}
    for name, most in _LIMITS.items():
        if name in intent:
            out[name] = _text(intent[name], most)
    if "focus" in intent:
        if type(intent["focus"]) is not str or intent["focus"] not in FOCUS:
            raise ValueError("invalid_intent")
        out["focus"] = intent["focus"]
    if "values" in intent:
        given = intent["values"]
        if type(given) is not dict or not given:
            raise ValueError("invalid_intent")
        if len(given) > schema.MAX_FIELDS:
            raise ValueError("limit")
        out["values"] = {}
        for label, value in given.items():
            label = _text(label, schema.MAX_TITLE)
            _put(out["values"], label, _value(label, value, action == "update"), "invalid_intent")
        if len(json.dumps(out["values"], ensure_ascii=False).encode()) > schema.MAX_VALUES:
            raise ValueError("limit")
    return out


def _put(values: dict, label: str, value, code: str = "ambiguous") -> None:
    if label.casefold() in (known.casefold() for known in values):
        raise ValueError(code)
    values[label] = value


def parse(text: str) -> dict:
    """The intent ``text`` states, or an ``ask`` when it takes the owner's own Spaces to tell."""
    text = _text(text, MAX_TEXT)
    intent, sure = _Sentence(text).read()
    if not sure or intent.keys() & {"loose", "entry"} or not _SHAPES[intent["action"]][0] <= intent.keys():
        intent = {"action": "ask", "text": text}
    return validate(intent)


# ---------- sentences ----------

class _Sentence:
    """One request taken apart. ``read`` gives ``(intent, sure)``. The intent may lack its ``target`` and may carry
    ``loose``, details whose field only the Space's definition can tell, or ``entry``, the old and new name when either
    an entry or a part of the layout may be renamed. ``titles`` are the owner's Spaces, if known."""

    def __init__(self, text: str, titles: tuple = ()):
        if _MARK.search(text):
            raise ValueError("unsupported")
        self.text, self.kept = text, []
        said = builder._QUOTED.sub(lambda m: self._keep(m[0], m[1] or m[2] or m[3]), text)
        if re.search("[\"“”]", said):
            raise ValueError("ambiguous")
        said = _TRAIL.sub("", " ".join(said.split()))
        # Titles may hold the very words that part a sentence ("Things to buy"), so known ones are set aside like quotes.
        # Not after "a space for": that says what a new one is about.
        found = [m.span(1) for title in titles for m in re.finditer(
            r"(?<!\w)(?<!space )(?:to|in|into|on|onto|from|for|of|under|show|display|view|rename|redesign|customi[sz]e|"
            r"restyle)\s+"
            rf"(?:(?:my|the|our)\s+)?({re.escape(title)})(?!\w)", said, re.I)]
        spans = []
        for start, end in sorted(found, key=lambda at: at[0] - at[1]):
            if all(end <= a or b <= start for a, b in spans):
                spans.append((start, end))
        for start, end in sorted(spans, reverse=True):
            said = said[:start] + self._keep(said[start:end], said[start:end]) + said[end:]
        self.said, self.where, self.sure = self._lead(said), None, True
        if m := self._says(r"(?:in|on|to|from|for)\s+(.+?)\s*[,:]\s+(.+)"):
            self.where, self.said = self._target(m[1]), self._lead(m[2])

    @staticmethod
    def _lead(text: str) -> str:
        return _LEAD.sub("", text, count=1) if _LEAD.match(text) else text

    def _keep(self, raw: str, name: str) -> str:
        self.kept.append((raw, name.strip()))
        return chr(0xE000 + len(self.kept) - 1)

    def _open(self, text: str, raw: bool = False) -> str:
        """``text`` with its quoted names back: ``raw`` as they were typed, else without the quotes."""
        return _MARK.sub(lambda m: self.kept[ord(m[0]) - 0xE000][0 if raw else 1], text).strip()

    def _says(self, pattern: str):
        return re.fullmatch(pattern, self.said, re.I)

    def _target(self, text: str) -> str:
        """A Space's name: quoted as written, otherwise with the capital the builder gives a title."""
        text = re.sub(r"\s+space$", "", _ARTICLE.sub("", text, count=1) if _ARTICLE.match(text) else text, flags=re.I)
        name = self._open(text)
        return name if _MARK.match(text) else name[:1].upper() + name[1:]

    def _split(self, text: str, words: str) -> tuple:
        """``(before, the Space's name or None, details after it, whether only one reading fits)``."""
        found = list(re.finditer(rf"(?<=\s)(?:{words})\s+(?:(?:my|the|our)\s+)?(?=\S)", text, re.I))
        if self.where or not found:
            return text, self.where, "", True
        named = [m for m in found if _MARK.match(text, m.end())]
        at = (named or found)[-1]
        after = text[at.end():]
        if named:
            name, rest = after[0], re.sub(rf"^(?:\s+space\b)?(?:{_CUT})?", "", after[1:], flags=re.I)
        else:
            name, rest = (re.split(_CUT, after, maxsplit=1, flags=re.I) + [""])[:2]
        return text[:at.start()].strip(), self._target(name), rest.strip(), bool(named) or len(found) == 1

    def _leave(self, text: str, words: str, details: bool = False):
        """Take the Space's name out of ``text``; without ``details`` nothing may follow it."""
        before, self.where, rest, sure = self._split(text, words)
        self.sure = self.sure and sure
        if details:
            return before, rest
        if rest:
            raise ValueError("ambiguous")
        return before

    def _details(self, text: str) -> tuple:
        """``(values under stated or usual labels, details without a clear label)``."""
        values, loose = {}, []
        text = _LONG_DATE.sub(r"\1 \2 \3", text)
        for part in re.split(r"\s*[,;]\s+(?:and\s+)?|\s+and\s+", text, flags=re.I):
            part = part.strip()
            money = _MONEY.fullmatch(part)
            per = re.fullmatch(_PER, part, re.I)
            if money and (money["sign"] or money["unit"] or money["per"]):
                _put(values, self._label(money["label"] or "cost"), money["n"].replace(",", ""))
                per = money if money["per"] else None
            elif not per and (m := _LABELLED.fullmatch(part)):
                _put(values, self._label(m[1]), self._open(m[2]))
            elif not per and part:
                loose.append(self._open(part))
            if per:
                _put(values, "Billing", _PERIODS[per["per"].lower()])
        return values, loose

    def _label(self, text: str) -> str:
        text = self._open(_ARTICLE.sub("", text, count=1) if _ARTICLE.match(text) else text)
        return text[:1].upper() + text[1:]

    def _done(self, action: str, **parts) -> tuple:
        out = {"action": action, **{k: v for k, v in parts.items() if v}}
        if self.where:
            if action in ("create", "news", "list", "open"):
                raise ValueError("ambiguous")
            out["target"] = self.where
        return out, self.sure

    def read(self) -> tuple:
        says = self._says
        if says(r"(?:(?:list|show|open|view|see|display)\s+(?:me\s+)?)?(?:all\s+)?(?:of\s+)?(?:(?:my|the|our)\s+)?spaces|"
                r"(?:what|which) spaces (?:do i have|are there|have i got)"):
            return self._done("list")
        if m := says(r"(?:(?:give|send|get|show)\s+me\s+|what(?:['’]?s| is)\s+)?(?:(?:an?|the|my)\s+)?"
                     r"link\s+(?:to|for)\s+(.+)"):
            if re.fullmatch(r"(?:(?:all|my|the|our)\s+)*spaces", m[1], re.I):
                return self._done("list")
            return self._done("open", target=self._target(m[1]))
        if m := says(r"undo(?:\s+(?:it|that|this|(?:(?:my|the)\s+)?(?:last|latest|previous)(?:\s+(?:change|edit|one))?))?"
                     r"(?:\s+(?:to|in|on|for|from)\s+(.+))?|undo\s+(.+)"):
            if m[1] or m[2]:
                self.where = self._target(m[1] or m[2])
            return self._done("undo")
        return self._news() or self._chart() or self._layout() or self._change() or self._whole()

    def _news(self):
        plain = re.sub(r"\s+focus$", "", self.said, flags=re.I).casefold()
        for focus, label in FOCUS.items():
            if plain == re.sub(r" focus$", "", label).casefold():
                return self._done("news", focus=focus)
        if self._says(rf"(?:only\s+)?{_AI}") and re.search(r"\b(?:only|just)\b", self.text, re.I):
            return self._done("news", focus="ai_only")
        if not (_NEWS.search(self.said) and _NEWS_ASK.match(self.said)) or re.search(
                r"\b(?:with|has|having)\s+(?!(?:only\s+|just\s+|no\s+)?(?:an?\s+|the\s+)?"
                r"(?:focus|daily|morning|top|ai|startups?|gadgets?|big)\b)",
                self.said, re.I):
            return None
        return self._done("news", focus=self._coverage())

    def _coverage(self) -> str | None:
        """The coverage the words name. None when they name none, or several that are not one of the choices."""
        if re.search(r"\bnot\s+(?:only|just)\b", self.said, re.I):
            return None
        said = _NEWS_LESS.sub(" ", self.said)
        about = {topic for topic, words in _NEWS_ABOUT.items() if re.search(rf"\b{words}", said, re.I)}
        if _NEWS_AI.search(said):
            about.discard("top")
        for focus, topics in (("top", {"top"}), ("ai_only", {"ai"}), ("gadgets", {"gadgets"})):
            if about == topics:
                return focus
        return "ai_startups" if "startups" in about and about <= {"ai", "startups"} else None

    def _chart(self):
        if m := self._says(r"(?:chart|plot|graph)\s+(.+)"):
            text = self._leave(m[1], "to|in|into|on|for|from")
        elif m := _CHART.fullmatch(self.said):
            if (m["style"] or "").lower() in builder._OTHER_STYLES:
                raise ValueError("unsupported")
            text = self._leave(m["what"], "to|in|into|on|for|from")
        else:
            before, where, rest, sure = self._split(self.said, "to|in|into|on|for")
            if rest or not (m := _CHART_LAST.fullmatch(before)):
                return None
            if m["what"].strip().lower() in builder._OTHER_STYLES:
                raise ValueError("unsupported")
            self.where, self.sure = where, sure
            text = (m["what"].strip() or "chart") + (m["by"] or "")
        return self._done("chart", text=self._open(text, raw=True))

    def _layout(self):
        """A change to the Space itself, in the builder's own words with the Space's name taken out."""
        says = self._says
        verbs = r"(?:add|include|rename|remove|delete|drop|hide|move|replace|swap|change|turn|show|display|call|name)"
        if not self.where and (m := says(
                r"(?:redesign|customi[sz]e|restyle)\s+(.+?)(?:\s*[:,]\s*|\s+(?:to|by|with|and)\s+)(.+)")):
            self.where, text = self._target(m[1]), self._open(m[2], raw=True)
            text = re.sub(r"^(?:have|adding)\s+", "", text, flags=re.I)
            self.sure = not re.search(r"\s(?:to|by|with|and)\s", m[2], re.I)       # "Things to buy: add a due date"
            return self._done("redesign", text=text if re.match(rf"{verbs}\s", text, re.I) else "add " + text)
        if not self.where and (m := says(r"(?:show|display|view)\s+(.+?)\s+as\s+(.+)")):
            self.where = self._target(m[1])
            return self._done("redesign", text="show it as " + self._open(m[2], raw=True))
        if m := says(r"rename\s+(.+?)\s+(?:to|as)\s+(.+)"):
            new = m[2]
            at = re.search(rf"\s+in\s+(?:(?:my|the)\s+)?({_MARK.pattern})(?:\s+space)?$", new, re.I)
            if at and not self.where:
                self.where, new = self._target(at[1]), new[:at.start()]
            if self.where:
                return self._done("redesign", text=self._open(f"rename {m[1]} to {new}", raw=True),
                                  entry=(self._open(m[1]), self._open(new)))
            self.sure = not re.search(r"\sin\s", new, re.I)
            self.where = self._target(m[1])
            return self._done("redesign", text=f'call it "{self._open(new)}"')
        if m := says(r"(move\s+.+?\s+to\s+(?:the\s+)?(?:top|bottom|start|end))(?:\s+(?:in|of|on)\s+(.+))?"):
            if m[2]:
                self.where = self._target(m[2])
            return self._done("redesign", text=self._open(m[1], raw=True))
        if self.where and says(r"(?:show|display|hide|call it|name it)\s+.+"):
            return self._done("redesign", text=self._open(self.said, raw=True))
        if m := says(r"(add|include|show|display|remove|delete|drop|hide)\s+(.+)"):
            taking = m[1].lower() in ("remove", "delete", "drop", "hide")
            body, where, rest, sure = self._split(m[2], "from|in|on" if taking else "to|in|into|on")
            if _VIEW.fullmatch(body):
                if rest:
                    raise ValueError("ambiguous")
                self.where, self.sure = where, sure
                body = re.sub(r"\s+(?:field|column)(?=\s*\()", "", body, flags=re.I)       # "a size field (S, M)"
                return self._done("redesign", text=f"{m[1].lower()} {self._open(body, raw=True)}")
        return None

    def _change(self):
        """A change to one entry."""
        says = self._says
        if m := says(r"(?:add|put|insert|include)\s+(.+)"):
            body, rest = self._leave(m[1], "to|in|into|on|onto|under", details=True)
            body = re.sub(r"^(?:an?\s+)?(?:new\s+)?(?:(?:entry|item|row)\s+for|\w+\s+(?:called|named))\s+", "", body, flags=re.I)
            name, more = (re.split(_CUT, body, maxsplit=1, flags=re.I) + [""])[:2]
            values, loose = {"Name": self._open(re.sub(r"^(?:an?|some|my)\s+", "", name))}, []
            for text in filter(None, (more, rest)):
                got, unclear = self._details(text)
                loose += unclear
                for label, value in got.items():
                    _put(values, label, value)
            return self._done("add", values=values, loose=loose)
        if m := says(r"(?:remove|delete|drop|take)\s+(.+)"):
            return self._done("remove", row=self._open(self._leave(m[1], "from|off|in|on")))
        if m := says(r"(?:clear|empty)\s+(?:the\s+)?(.+?)\s+(?:of|for|on)\s+(.+)"):
            row = self._open(self._leave(m[2], "in|on|under"))
            return self._done("update", values={self._label(m[1]): None}, row=row)
        if m := says(r"mark\s+(.+)"):
            body = self._leave(m[1], "in|on|under")
            if not (m := re.fullmatch(r"(.+?)\s+as\s+(.+)|(.+)\s+(\S+)", body, re.I)):
                raise ValueError("ambiguous")
            return self._done("update", loose=[self._open(m[2] or m[4])], row=self._open(m[1] or m[3]))
        if m := says(r"(?:change|update|set|edit|switch|move|raise|lower)\s+(.+)"):
            body = self._leave(m[1], "in|on|under")
            if not (m := re.fullmatch(r"(.+?)\s+to\s+(.+)", body, re.I)):
                raise ValueError("ambiguous")
            self.sure = self.sure and " to " not in m[2].lower()
            row, (values, loose) = m[1], self._details(m[2])
            if named := re.fullmatch(r"the\s+(?P<label>.+?)\s+(?:of|for|on)\s+(?P<row>.+)|"
                                     r"(?P<row2>.+?)['’]s\s+(?P<label2>.+)", row, re.I):
                row = named["row"] or named["row2"]
                values, loose = _relabel(values, loose, self._label(named["label"] or named["label2"])), []
            elif re.search(r"\s(?:of|for)\s|\b(?:cost|price|fee|amount|date|billing|name)$", row, re.I):
                self.sure = False                     # "Netflix setup fee": the entry's name or a field of it
            return self._done("update", values=values, loose=loose, row=self._open(row))
        return None

    def _whole(self) -> tuple:
        if m := self._says(r"(?:open|show|view|see|display|go to|take me to|pull up|bring up|check)\s+(?:me\s+)?(.+)|"
                           r"what(?:['’]?s| is) (?:in|on)\s+(.+)"):
            return self._done("open", target=self._target(m[1] or m[2]))
        if _CREATE.match(self.said):
            return self._done("create", text=re.sub(r"\bspace\s+about\b", "space for", self.text, flags=re.I))
        raise ValueError("unsupported")


def _relabel(values: dict, loose: list, label: str) -> dict:
    """The one stated value under ``label``; how often it is billed stays a detail of its own."""
    per = {k: v for k, v in values.items() if k.casefold() == "billing" and len(values) + len(loose) > 1}
    found = [*(v for k, v in values.items() if k not in per), *loose]
    if len(found) != 1:
        raise ValueError("ambiguous")
    return {label: found[0], **per}


# ---------- the owner's Spaces ----------

def resolve(ctx: Context, intent: dict) -> dict:
    """What ``intent`` means for this owner: a list, a Space to open, a review to confirm, or choices."""
    if getattr(ctx, "actor", None) not in ("web", "desktop"):
        raise ValueError("forbidden")
    spaces = _call(ctx, op="list")["spaces"]       # first of all: whether this caller may see anything
    try:
        intent = validate(intent)
        if intent["action"] == "ask":
            intent = _asked(intent["text"], spaces)
        return _ACTIONS[intent["action"]](ctx, spaces, intent)
    except _Choice as found:
        if len(found.pairs) > MAX_CHOICES:
            raise ValueError("ambiguous") from None
        return {"type": "choose", "question": found.question,
                "choices": [{"label": label, "intent": validate(choice)} for label, choice in found.pairs]}


def _call(ctx: Context, **request) -> dict:
    reply = importlib.import_module(".service", __package__).handle(ctx, request)
    if reply.get("ok") is not True:
        raise ValueError(reply["code"])
    return reply


def _review(ctx: Context, kind: str, **change) -> dict:
    return {"type": "review", "review": _call(ctx, op="preview", change={"kind": kind, **change})}


def _asked(text: str, spaces: list) -> dict:
    if len(same := [s for s in spaces if _norm(s["title"]) == _norm(text)]) == 1:
        return {"action": "open", "target": same[0]["id"]}
    intent, _ = _Sentence(text, tuple(s["title"] for s in spaces)).read()
    if "target" in _SHAPES[intent["action"]][0] and "target" not in intent:
        if intent["action"] == "remove" and any(_core(s["title"]) == _core(intent["row"]) for s in spaces):
            raise ValueError("unsupported")        # a whole Space is archived on its page, not removed
        if not spaces:
            raise ValueError("not_found")
        raise _Choice("Which Space?", [
            (_short(s["title"]), {"action": "ask", "text": f'in "{_name(s, spaces)}", {text}'}) for s in spaces])
    if not _SHAPES[intent["action"]][0] - {"values"} <= intent.keys():
        raise ValueError("ambiguous")
    return intent


def _norm(text: str) -> str:
    return " ".join(str(text).split()).casefold()


def _core(text: str) -> str:
    """A name without its article, a closing "space" and plural endings."""
    text = re.sub(r"^(?:an?|the|my|our)\s+|\s+space$", "", _norm(text))
    if text == "tech news page":
        text = "tech news"
    return " ".join(word.removesuffix("s") for word in text.split())


def _words(text: str) -> set:
    return {word.removesuffix("s") for word in re.findall(r"\w+", text.casefold())}


def _short(text, limit: int = 60) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _name(space: dict, spaces: list) -> str:
    """What a choice calls this Space: its title, or its id when the title is shared or can't be quoted."""
    shared = sum(_norm(s["title"]) == _norm(space["title"]) for s in spaces) > 1
    return space["id"] if shared or re.search("[\"“”]", space["title"]) else space["title"]


def _space(spaces: list, intent: dict) -> dict:
    """The one Space ``target`` names."""
    want = intent["target"]
    for same in (lambda s: s["id"] == want, lambda s: s["title"] == want, lambda s: _norm(s["title"]) == _norm(want),
                 lambda s: _core(s["title"]) == _core(want)):
        found = [s for s in spaces if same(s)]
        if len(found) == 1:
            return found[0]
        if found:
            break
    found = found or [s for s in spaces if _words(want) and _words(want) <= _words(s["title"])]
    if not found:
        raise ValueError("not_found")
    if "loose" in intent:                              # its details have no field yet, so no choice could carry them
        raise ValueError("ambiguous")
    raise _Choice(f'Which Space do you mean by "{_short(want)}"?', [
        (_short(s["title"]) + (f" ({i})" if len(found) > 1 and _name(s, spaces) == s["id"] else ""),
         {**intent, "target": _name(s, spaces)}) for i, s in enumerate(found, 1)])


def _detail(ctx: Context, space: dict, offset: int = 0) -> dict:
    """One page of the Space, still at the revision the caller matched."""
    out = _call(ctx, op="show", id=space["id"], offset=offset)["space"]
    if out["rev"] != space["rev"] or out["archived"] != space["archived"]:
        raise ValueError("stale")
    return out


def _rows(ctx: Context, space: dict, page: dict) -> list:
    rows = list(page["rows"])
    while len(rows) < page["total"]:
        more = _detail(ctx, space, len(rows))["rows"]
        if not more:
            raise ValueError("stale")
        rows += more
    return rows


# ---------- fields and values ----------

def _name_field(fields: list) -> dict | None:
    """The text field that names an entry."""
    texts = [f for f in fields if f["type"] == "text"]
    return next((f for f in texts if f["label"].casefold() in ("name", "title", "item")), texts[0] if texts else None)


def _fields(fields: list, label: str) -> list:
    """The fields ``label`` may mean: those it names, else those whose longer name contains it."""
    want = _norm(label)
    for same in (lambda f: want in (_norm(f["label"]), f["key"]), lambda f: _core(f["label"]) == _core(want)):
        if found := [f for f in fields if same(f)]:
            return found
    if want in ("name", "title", "item"):
        return [f for f in (_name_field(fields),) if f]
    found = [f for f in fields if _words(want) and _words(want) <= _words(f["label"])]
    if not found and want in ("cost", "price", "amount"):
        found = [f for f in fields if f["type"] == "money"]
    if not found and re.match(r"renew", want):
        found = [f for f in fields if f["type"] == "date" and re.search(r"\brenew", f["label"], re.I)]
    return found


def _day(text: str) -> str:
    text = " ".join(re.sub(r"(?<=\d)(?:st|nd|rd|th)\b|[.,]", " ", text).split()) if not text[:4].isdigit() else text
    for form in ("%Y-%m-%d", "%B %d %Y", "%b %d %Y", "%d %B %Y", "%d %b %Y"):
        try:
            return date.isoformat(datetime.strptime(text, form).date())
        except ValueError:
            pass
    raise ValueError("invalid_values")


def _typed(field: dict, value):
    """``value`` as the service stores it: money in whole cents, a choice spelled as defined."""
    kind = field["type"]
    if value is None:
        return None
    if kind == "bool" and type(value) is str:
        value = {"yes": True, "true": True, "no": False, "false": False}.get(value.casefold())
    if kind == "money":
        m = re.fullmatch(rf"(-?)\$?({_NUMBER})", value) if type(value) is str else None     # 5 could be dollars or cents
        if m:
            whole, _, part = m[2].replace(",", "").partition(".")
            return (-1 if m[1] else 1) * (int(whole) * 100 + int(part.ljust(2, "0")))
    elif kind == "number":
        if type(value) in (int, float):
            return value
        if type(value) is str and re.fullmatch(r"-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?", value):
            value = value.replace(",", "")
            return float(value) if "." in value else int(value)
    elif kind == "bool":
        if type(value) is bool:
            return value
    elif type(value) is str:
        if kind == "date":
            return _day(value)
        if kind != "enum":
            return value
        for option in field["options"]:
            if _norm(option) == _norm(value):
                return option
    raise ValueError("invalid_values")


def _fits(field: dict, value) -> bool:
    try:
        _typed(field, value)
    except ValueError:
        return False
    return True


def _loose(fields: list, text: str) -> list:
    """The ``(field, value)`` pairs a detail without a clear label may mean: "stage New", "not packed", "yearly"."""
    words = text.split()
    for names in (lambda f, head: _norm(f["label"]) == head, lambda f, head: f in _fields(fields, head)):
        for at in range(len(words) - 1, 0, -1):
            found = [f for f in fields if names(f, _norm(" ".join(words[:at])))]
            value = re.sub(r"^(?:(?:is|on|to|as|of|at)\s+|[=:]\s*)", "", " ".join(words[at:]), flags=re.I)
            if found := [(f, value) for f in found if f["type"] != "bool" or _fits(f, value)]:
                return found
    for bare, value in ((text, True), (re.sub(r"^(?:not\s+|un|in)", "", text, flags=re.I), False)):
        if found := [(f, value) for f in fields if f["type"] == "bool" and _norm(f["label"]) == _norm(bare)]:
            return found
    for kinds in (("enum",), ("date",), ("money", "number")):
        if found := [(f, text) for f in fields if f["type"] in kinds and _fits(f, text)]:
            return found
    return []


def _values(space: dict, fields: list, intent: dict) -> tuple:
    """``intent`` with every detail under its field's own label, and the same details typed by field key."""
    given, found = dict(intent.get("values", {})), []
    per = next((k for k in given if _norm(k) == "billing" and given[k] in _PERIODS.values()), None)
    if per and not _fields(fields, per):
        period = given.pop(per)
        choices = [(f, period) for f in fields if f["type"] == "enum" and _fits(f, period)]
        stated = {_PERIODS[w] for f in _fields(fields, "cost") for w in _norm(f["label"]).split() if w in _PERIODS}
        if choices:
            found.append(choices)
        elif stated and stated != {period}:
            raise ValueError("ambiguous")          # a yearly price does not belong in "Monthly cost"
        elif not stated:
            if not given or "loose" in intent:
                raise ValueError("unknown_field")
            raise _Choice(f'"{_short(space["title"])}" has no field for "{period}". Continue without it?',
                          [(f"Continue without {period.lower()}", {**intent, "values": given})])
    found += [[(f, value) for f in _fields(fields, label)] for label, value in given.items()]
    found += [_loose(fields, text) for text in intent.get("loose", ())]
    if not found or not all(found):
        raise ValueError("unknown_field")
    several = [pairs for pairs in found if len(pairs) > 1]
    if len(several) > 1:
        raise ValueError("ambiguous")
    settled = [pairs[0] for pairs in found if len(pairs) == 1]
    if len({f["key"] for f, _ in settled}) < len(settled):
        raise ValueError("ambiguous")
    rest = {f["label"]: value for f, value in settled}
    base = {k: v for k, v in intent.items() if k != "loose"}
    if several:
        pairs = [(f, value) for f, value in several[0] if f["label"] not in rest and _fits(f, value)]
        if not pairs:
            raise ValueError("invalid_values")
        raise _Choice(f'Which field is "{_short(pairs[0][1])}"?', [
            (_short(f["label"]), {**base, "values": {**rest, f["label"]: value}}) for f, value in pairs])
    return {**base, "values": rest}, {f["key"]: _typed(f, value) for f, value in settled}


# ---------- entries ----------

def _shown(field: dict, value) -> str:
    if type(value) is bool:
        return "yes" if value else "no"
    if field["type"] == "money":
        return f'{"-" if value < 0 else ""}{abs(value) // 100}.{abs(value) % 100:02d}'
    return _short(value, 40)


def _matching(fields: list, rows: list, intent: dict) -> tuple:
    """``(rows, intent, exact)`` for the entry ``row`` names. "Netflix cost" may also be Netflix and the field Cost."""
    first, want = _name_field(fields) or fields[0], intent["row"]
    names = {}
    for row in rows:
        if (value := row["values"].get(first["key"])) is not None:
            names[row["id"]] = value if type(value) is str else _shown(first, value)

    def named(text: str) -> list:
        for form in (_norm, _core):
            if found := [row for row in rows if row["id"] in names and form(names[row["id"]]) == form(text)]:
                return found
        return []
    if found := named(want):
        return found, intent, True
    if intent["action"] == "update":
        given = intent.get("values", {})
        words = re.sub(r"['’]s(?=\s)", "", want).split()
        splits = [(" ".join(words[:at]), " ".join(words[at:])) for at in range(1, len(words))]
        splits += [(m[2], m[1]) for m in [re.fullmatch(r"(?:the\s+)?(.+?)\s+(?:of|for|on)\s+(.+)", want, re.I)] if m]
        for name, label in splits:
            meant = _fields(fields, label)
            if len(meant) == 1 and (found := named(name)) and all(
                    k.casefold() in ("cost", "billing") or meant[0] in _fields(fields, k) for k in given):
                base = {k: v for k, v in intent.items() if k != "loose"}
                values = _relabel(given, intent.get("loose", []), meant[0]["label"])
                return found, {**base, "row": name, "values": values}, True
    near = [row for row in rows if row["id"] in names and _words(want) and _words(want) <= _words(names[row["id"]])]
    return near, intent, False


def _pick(fields: list, rows: list, found: list, exact: bool, intent: dict) -> str:
    """The id of the one entry meant, or choices."""
    if not found:
        raise ValueError("row_not_found")
    if exact and len(found) == 1:
        return found[0]["id"]
    place = {row["id"]: i for i, row in enumerate(rows, 1)}
    raise _Choice(f'Which entry do you mean by "{_short(intent["row"])}"?', [
        (f"{place[row['id']]}. " + _short("; ".join(f'{f["label"]}: {_shown(f, row["values"][f["key"]])}'
                                                   for f in fields if f["key"] in row["values"]), 100),
         {**intent, "row": row["id"]}) for row in found])


# ---------- actions ----------

def _list(ctx: Context, spaces: list, intent: dict) -> dict:
    return {"type": "list", "spaces": spaces}


def _open(ctx: Context, spaces: list, intent: dict) -> dict:
    if "target" not in intent:
        if not spaces:
            raise ValueError("not_found")
        raise _Choice("Which Space?", [(_short(s["title"]), {**intent, "target": _name(s, spaces)}) for s in spaces])
    try:
        return {"type": "open", "id": _space(spaces, intent)["id"]}
    except ValueError:
        if _norm(intent["target"]) != NEWS_TITLE.casefold():
            raise
    return _news(ctx, spaces, {"action": "news"})      # "show me the tech news" before there is such a Space


def _create(ctx: Context, spaces: list, intent: dict) -> dict:
    return _review(ctx, "describe", text=intent["text"])


def _redesign(ctx: Context, spaces: list, intent: dict) -> dict:
    space = _space(spaces, {k: v for k, v in intent.items() if k != "entry"})
    if "entry" in intent:
        old, new = intent["entry"]
        page = _detail(ctx, space)
        fields = page["definition"]["fields"]
        parts = {_core(name) for name in (*(f["label"] for f in fields),
                                          *(v["title"] for v in page["definition"]["widgets"]))}
        update = {"action": "update", "target": space["id"], "row": old, "values": {"Name": new}}
        if _core(old) not in parts and _matching(fields, _rows(ctx, space, page), update)[2]:
            return _entry(ctx, spaces, update)
    return _review(ctx, "redesign", id=space["id"], rev=space["rev"], text=intent["text"])


def _add(ctx: Context, spaces: list, intent: dict) -> dict:
    space = _space(spaces, intent)
    fields = _detail(ctx, space)["definition"]["fields"]
    return _review(ctx, "add", id=space["id"], rev=space["rev"], values=_values(space, fields, intent)[1])


def _entry(ctx: Context, spaces: list, intent: dict) -> dict:
    """Update or remove one entry."""
    space = _space(spaces, intent)
    page = _detail(ctx, space)
    fields, rows = page["definition"]["fields"], _rows(ctx, space, page)
    if _ROW_ID.fullmatch(intent["row"]):
        found, exact = [row for row in rows if row["id"] == intent["row"]], True
    else:
        found, intent, exact = _matching(fields, rows, intent)
    change = {"id": space["id"], "rev": space["rev"]}
    if found and intent["action"] == "update":
        intent, change["values"] = _values(space, fields, intent)
    return _review(ctx, intent["action"], **change, row=_pick(fields, rows, found, exact, intent))


def _undo(ctx: Context, spaces: list, intent: dict) -> dict:
    try:
        space = _space(spaces, intent)
    except ValueError as missing:                      # an archived Space can still be brought back this way
        if str(missing) != "not_found":
            raise
        space = _space(_call(ctx, op="list", archived=True)["spaces"], intent)
    return _review(ctx, "undo", id=space["id"], rev=space["rev"])


def news_definition(focus: str) -> dict:
    return {"schema": CONTRACT, "title": NEWS_TITLE,
            "fields": [{"key": f"tech_news_{focus}", "label": "Coverage", "type": "text"}],
            "widgets": [{"type": "table", "title": "Headlines"}]}


def _news(ctx: Context, spaces: list, intent: dict) -> dict:
    if "focus" not in intent:
        raise _Choice("What should Tech News cover?", [(label, {"action": "news", "focus": focus})
                                                       for focus, label in FOCUS.items()])
    have = {}
    for space in spaces:
        if space["title"] == NEWS_TITLE:
            definition = _detail(ctx, space)["definition"]
            if any(definition == news_definition(focus) for focus in FOCUS):
                news = importlib.import_module(".news", __package__)
                current = news.handle(ctx, {"op": "news", "id": space["id"], "action": "read"})
                have[current["focus"]] = space
    if intent["focus"] in have:
        return {"type": "open", "id": have[intent["focus"]]["id"]}
    if have:
        raise _Choice("You already have Tech News. Open it to change what it covers?",
                      [(f"Open {NEWS_TITLE}", {"action": "open", "target": next(iter(have.values()))["id"]})])
    return _review(ctx, "create", definition=news_definition(intent["focus"]))


def _chart(ctx: Context, spaces: list, intent: dict) -> dict:
    space = _space(spaces, intent)
    definition = _detail(ctx, space)["definition"]
    fields = definition["fields"]
    text = " ".join(intent["text"].split())
    if m := _CHART.fullmatch(text) or re.fullmatch(
            r"(?:an?\s+)?(?P<what>(?:.*\s)?(?P<style>\S+)\s+)?(?:chart|graph)", text, re.I):
        if (m["style"] or "").lower() in builder._OTHER_STYLES:
            raise ValueError("unsupported")
        text = m["what"] or ""
    numbers = [f for f in fields if f["type"] in schema.WIDGETS["chart"][0]]
    groups = [f for f in fields if f["type"] in schema.WIDGETS["chart"][2]]
    parts = [(text, None), *((text[:m.start()], text[m.end():])
                             for m in re.finditer(r"\s+(?:by|per|over)\s+", text, re.I))]
    for what, by in parts:
        what, by = (s and s.strip().strip('"“”').strip() for s in (what, by))
        found = _fields(numbers, what) if what else numbers
        if by and _norm(by) in ("time", "date"):
            group = _fields(groups, by) or [f for f in groups if f["type"] == "date"]
        else:
            group = _fields(groups, by) if by else [None]
        if found and group:
            break
    else:
        raise ValueError("unknown_field")
    pairs = [(f, g) for f in found for g in group]
    if len(pairs) > 1:
        raise _Choice("What should the chart show?", [
            (_short(_chart_title(f, g)), {**intent, "text": f'"{f["label"]}"' + (f' by "{g["label"]}"' if g else "")})
            for f, g in pairs])
    field, group = pairs[0]
    widget = {"type": "chart", "title": _chart_title(field, group)[:schema.MAX_TITLE].strip(), "field": field["key"],
              **({"group": group["key"]} if group else {})}
    same = ("type", "field", "group")
    if any(all(w.get(k) == widget.get(k) for k in same) for w in definition["widgets"]):
        raise ValueError("no_change")
    return _review(ctx, "revise", id=space["id"], rev=space["rev"],
                   definition={**definition, "widgets": [*definition["widgets"], widget]})


def _chart_title(field: dict, group: dict | None) -> str:
    return field["label"] + (f' by {group["label"][0].lower()}{group["label"][1:]}' if group else "")


_ACTIONS = {"list": _list, "open": _open, "create": _create, "redesign": _redesign, "add": _add, "update": _entry,
            "remove": _entry, "undo": _undo, "news": _news, "chart": _chart}
