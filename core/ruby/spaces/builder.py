"""Turn a plain-language request into a Ruby Spaces definition (pure, no model, no provider).

``build(text)`` drafts a new definition; ``build(text, current)`` revises one and keeps every field it has. The request is
split into clauses and list items, and each must fit a known form. Whatever doesn't fit refuses the whole request, so
nothing asked for is silently dropped or guessed. Quoting a name takes it literally ("Terms and conditions").

``ValueError`` codes, besides those of :mod:`ruby.spaces.schema`:
``needs_fields`` (nothing to record was named), ``needs_options`` (a board needs a field with choices), ``ambiguous``
(unclear, or more than one thing fits), ``unsupported`` (not something a Space can do), ``would_lose_data`` (would drop
or retype a field or choice) and ``no_change``.
"""
from __future__ import annotations

import re
import unicodedata

from .. import secrets
from . import schema, templates
from .contract import CONTRACT

MAX_REQUEST = 4000   # characters

# Quoted names and bracketed remarks are set aside as numbered marks, so commas and "and" inside them don't split.
_QUOTE, _BRACKET, _END = "\ue000", "\ue001", "\ue002"
_QUOTED = re.compile(r"\"([^\"]+)\"|\u201c([^\u201d]+)\u201d|(?<![^\s(,:])'([^']+)'(?![^\s),.;:!?])")
_MARK = re.compile(f"([{_QUOTE}{_BRACKET}])([0-9]+){_END}")

# A Space only records and shows. These ask for something it must not pretend to do.
_ACTION = re.compile(r"""
    \b(?:e-?mail|text|message|notify|remind|alert|ping|call|tell|warn)s?\s+(?:me|us|them|him|her|everyone|people|my)\b
  | \bsend(?:s|ing)?\b(?!\s+date) | \bautomatic(?:ally)?\b | \b(?:every|each)\s+(?:hour|week|month|year|morning|evening|night|\w*day)\b
  | \b(?:fetch|scrape|sync|execute)(?:e?s|ing)?\s+\w | \bruns?\s+(?:an?|the|this|some)\b | \bpull(?:s|ing)?\s+(?:in|from)\b
  | \bfrom\s+(?:my|the)\s | \bconnect(?:s|ed)?\s+(?:to|it|my)\b | \bshared?\s+(?:it|this|with)\b | \bgrants?\b
  | \bpublish\b | \bposts?\s+(?:it|to|on)\b | \bpays?\s+(?:it|for|my|the)\b | \bbuy\s | \bimport\b""", re.I | re.X)
_ASKING = re.compile(r"(?:what|who|why|how|when|where|which|is|are|do|does|did)\b", re.I)
_STRAY = re.compile(r"(?i:\b(?:me|you|that|which|when|whenever|if|then|or|not?|without|except|never|don['\u2019]?t|"
                    r"doesn['\u2019]?t|instead|should|must|please|every|but|only|nothing|none|everything|anything)\b)|\b(?:it|us)\b")
_COMMAND = re.compile(r"(?:give|enable|disable|refresh|unlock|ignore|delete|remove|allow|make|create|do|get|let|"
                      r"run(?!\s+(?:time|distance|date|type|name)\b))\s", re.I)   # not a name: "unlock the door"

_LEAD = re.compile(r"(?:(?:hey|hi|hello|ruby|ok|okay|please|now|and|also|then|just|can you|could you|would you|help me|"
                   r"let['\u2019]?s|i want|i need|i would like|i['\u2019]d like|it should|to)[ ,]+)+", re.I)
_CREATE = re.compile(r"(?:create|make|build|set up|start|design|draft|give)(?: (?:me|us))?\s+", re.I)
_TRACK = re.compile(r"(?:keep track of|track|organi[sz]e|manage|log|record)\s+", re.I)
_ARTICLES = re.compile(r"(?:(?:an?|the|my|our|some|their|its|another|extra|optional|also)\s+)+", re.I)
_FIELD_WORD = re.compile(r"(?:(?:an?|the|new|following|extra)\s+)*(?:fields?|columns?)(?:\s+(?:called|named|for))?(?:\s+|$)", re.I)
_JOIN = re.compile(
    r"\s+(?:(?P<fields>with|that ha(?:s|ve)|which has|having|including|includes|containing)"
    r"|(?P<purpose>to (?:track|manage|log|record|organi[sz]e|keep track of)|for (?:tracking|logging|managing)|"
    r"that tracks|which tracks|tracking)"
    r"|(?P<shown>that shows|showing|(?:shown|displayed|viewed) (?:as|in|with)|"
    r"as(?= an? (?:\w+ )?(?:board|checklist|table|chart|quiz)\b)))\s+", re.I)
_VERBS = r"(?:add|include|rename|remove|delete|drop|hide|move|replace|swap|change|turn|show|display|track|(?:call|name) (?:it|this))"
_CLAUSE = re.compile(rf"[.!?;]+(?:\s+|$)|\n+|(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s+(?=then\s))(?:then\s+)?(?:also\s+)?(?={_VERBS}\s)",
                     re.I)
_ITEM = re.compile(r"(?:\s*,\s*|\s+(?:and|plus|as well as|&)\s+)(?:(?:and|plus|also)\s+)*", re.I)
_GENERIC = r"(?:space|tool|tracker|app|page|dashboard|workspace)"

_TYPES = {word: kind for kind, words in {
    "text": "text,short text,words",
    "note": "note,notes,long text,paragraph",
    "number": "number,numbers,numeric,whole number,decimal",
    "money": "money,currency,dollars,us dollars,usd,$",
    "date": "date,day",
    "bool": "yes/no,yes or no,true/false,true or false,checkbox,check box,tick box,toggle",
}.items() for word in words.split(",")}
# What a name suggests when no type is given. The preview shows the result, and a widget may still settle a plain text.
_DATES = frozenset("date deadline birthday anniversary".split())
_NOTES = frozenset("note notes description details comments insight insights findings thoughts".split())
_BOOLS = frozenset("done complete completed paid packed bought finished watched watered active checked owned".split())
_MONEY = frozenset("cost price amount budget fee revenue spend spending salary rent income expense payment".split())
_DUE = frozenset("due renewal renews expires expiry".split())
_NUMBERS = frozenset("number quantity qty count score points rating reps sets weight distance age hours minutes pages "
                     "calories miles steps".split())

_KINDS = {word: kind for kind, words in {
    "chart": "chart,graph", "board": "board,kanban", "checklist": "checklist", "table": "table,grid,list",
    "form": "form", "quiz": "quiz,flashcards,flash cards", "counter": "scoreboard,counter,tally",
    "progress": "progress bar,progress", "summary": "summary,total,count", "note": "note,notes",
}.items() for word in words.split(",")}
_WEAK = frozenset("list counter tally progress summary total count note notes".split())   # as likely a field's name
_WIDGET = re.compile(
    rf"(?:(?P<pre>.+?)\s+)?(?P<word>{'|'.join(sorted(_KINDS, key=len, reverse=True))})"
    r"(?P<view>\s+(?:view|widget|panel|section))?(?:\s+(?:of|for|about|on)\s+(?P<of>.+?))?"
    r"(?:\s+(?:grouped\s+)?(?:by|per)\s+(?P<by>.+))?", re.I)
_PLAIN_STYLES = frozenset("bar kanban entry input data simple small".split())
_OTHER_STYLES = frozenset("pie line scatter area donut stacked radar".split())
_ADDED = {"checklist": ("Done", "bool"), "progress": ("Done", "bool"), "note": ("Notes", "note"), "counter": ("Count", "number")}

_ABOUT = r"(?: (?:about|on|for|into) .+)?"
_TOPICS = (
    ("business", r"(?:client|sales|deal|business) (?:pipeline|tracker)|pipeline|crm"),
    ("subscription", r"subscriptions?(?: tracker| costs)?"),
    ("research", r"research(?: (?:watch|tracker|log|notes))?" + _ABOUT),
    ("custom", r"packing (?:check)?list" + _ABOUT),
    ("quiz", r"(?:\S+ )?(?:quiz|flash ?cards)" + _ABOUT),
    ("scores", r"score ?keeper|score ?board|scores?(?: tracker)?" + _ABOUT),
)


def _words(text: str) -> list:
    return re.findall(r"\w+", text.casefold())


def _key(label: str, position: int, taken: set) -> str:
    plain = unicodedata.normalize("NFKD", label).encode("ascii", "ignore").decode().lower()
    key = re.sub(r"[^a-z0-9]+", "_", plain).strip("_") or f"field_{position}"
    if not key[0].isalpha():
        key = "field_" + key
    if key in schema.RESERVED_KEYS:
        key += "_field"
    key = base = key[:32].rstrip("_")
    n = 2
    while key in taken:
        key = f"{base[:29]}_{n}"
        n += 1
    return key


def _suggested(label: str) -> str:
    words = _words(label)
    last = words[-1] if words else ""
    if words[:2] == ["number", "of"]:
        return "number"
    if last in _DATES:
        return "date"
    if last in _NOTES:
        return "note"
    if last in _BOOLS or words[:1] in (["is"], ["has"]):
        return "bool"
    if _MONEY & {w.removesuffix("s") for w in words} and "of" not in words:
        return "money"
    if _DUE & set(words):
        return "date"
    return "number" if last in _NUMBERS and (last != "number" or len(words) == 1) else "text"


class _Draft:
    def __init__(self, text: str, doc: dict):
        self.doc = doc
        self.kept: list = []
        self.fresh: set = set()     # keys of fields added by this request
        self.guessed: set = set()   # of those, the ones that are text only because nothing said otherwise
        self.later = None           # while creating: widgets that wait until every field is known
        self.example = False        # still the untouched fields of a built-in example
        text = re.sub(r"\n\s*[-*\u2022]\s+", ", ", text.replace("\r\n", "\n").replace("\t", " "))
        text = _QUOTED.sub(lambda m: self._keep(_QUOTE, m[1] or m[2] or m[3]), text)
        if _ACTION.search(text) or re.search(r"[{}]", text):
            raise ValueError("unsupported")
        text = re.sub(r"\(([^()]*)\)", lambda m: self._keep(_BRACKET, m[1]), text)
        if re.search("[()\"\u201c\u201d]", text):
            raise ValueError("ambiguous")
        text = re.sub(r"\b(with|including|fields?|columns?|following)\s*:", r"\1 ", text, flags=re.I)
        self.clauses = [c for c in (re.sub(r"\s+", " ", part).strip(" ,") for part in _CLAUSE.split(text)) if c]

    def _keep(self, mark: str, text: str) -> str:
        self.kept.append(text)
        return f"{mark}{len(self.kept) - 1}{_END}"

    def _open(self, text: str) -> str:
        def back(m):
            inside = self._open(self.kept[int(m[2])])
            return inside if m[1] == _QUOTE else f"({inside})"
        return _MARK.sub(back, text)

    # -- names

    def _name(self, text: str, most: int = 6) -> str:
        """A label or title: quoted ones as written, others only when they read like a name."""
        text = text.strip(" ,:-")
        if (m := _MARK.fullmatch(text)) and m[1] == _QUOTE:
            return self._open(text).strip()
        if not text or _STRAY.search(text) or _COMMAND.match(text) or len(text.split()) > most:
            raise ValueError("ambiguous")
        text = self._open(text)
        return text[0].upper() + text[1:]

    def _title(self, text: str) -> str:
        return self._name(_ARTICLES.sub("", text, count=1) if _ARTICLES.match(text) else text, 12)

    def _find(self, text: str, exact: bool = False):
        """The one field ``text`` names, or None; ``ambiguous`` when several fit."""
        text = re.sub(r"\s+(?:fields?|columns?)$", "", _ARTICLES.sub("", text, count=1) if _ARTICLES.match(text) else text)
        want = _words(self._open(text).replace("_", " "))
        if not want:
            return None
        named = [(f, _words(f["label"])) for f in self.doc["fields"]]
        for f, words in named:
            if words == want or f["key"].split("_") == want:
                return f
        singular = [w.rstrip("s") for w in want]
        found = [f for f, words in named if [w.rstrip("s") for w in words] == singular]
        if not found and not exact:
            found = [f for f, words in named if set(singular) <= {w.rstrip("s") for w in words}]
        if len(found) > 1:
            raise ValueError("ambiguous")
        return found[0] if found else None

    # -- fields

    def _choices(self, text: str) -> list:
        names = [self._open(part).strip() for part in re.split(r"\s*(?:[,/|]|\bor\b|\band\b)\s*", text, flags=re.I) if part.strip()]
        names = [name[0].upper() + name[1:] if name.islower() else name for name in names]
        if len(names) < 2 or len({name.casefold() for name in names}) < len(names):
            raise ValueError("ambiguous")
        return names

    def _type(self, text: str):
        """(type, choices) when ``text`` states one, else None."""
        text = re.sub(r"^(?:an?|the)\s+", "", text.strip(), flags=re.I)
        if re.match(r"(?:e\.?g|i\.?e|for example|such as|like)\b", text, re.I):
            raise ValueError("ambiguous")
        if text.lower() in _TYPES:
            return _TYPES[text.lower()], None
        stated = re.fullmatch(r"(?:choices?|options?|one of|either|pick)(?:\s+(?:of|from))?\s*:?\s+(.+)", text, re.I)
        if stated:
            return "enum", self._choices(stated[1])
        return ("enum", self._choices(text)) if re.search(r"[,/|]|\bor\b", text, re.I) else None

    def _field(self, text: str) -> tuple:
        """(label, type or None, choices) of one list item."""
        text = re.sub(r"\s+(?:field|column)$", "", text, flags=re.I)
        stated = None
        if m := re.fullmatch(rf"(.+?)\s*{_BRACKET}([0-9]+){_END}", text):
            inside = self.kept[int(m[2])].strip()
            if inside.lower() in ("required", "mandatory"):
                raise ValueError("unsupported")   # every field is optional
            stated = self._type(inside)
            if stated or inside.lower() == "optional":
                text = m[1]
        elif m := re.fullmatch(r"(.+?)(?:\s+as\s+|\s*:\s*)(.+)", text, re.I):
            text, stated = m[1], self._type(m[2])
            if not stated:
                raise ValueError("ambiguous")
        elif m := re.fullmatch(r"(.+?)\s+(?:(checkbox|toggle)|in (?:us )?dollars)", text, re.I):
            text, stated = m[1], ("bool" if m[2] else "money", None)
        return self._name(text), *(stated or (None, None))

    def _add_field(self, label: str, kind=None, choices=None) -> dict:
        fields = self.doc["fields"]
        if any(f["label"].casefold() == label.casefold() for f in fields):
            raise ValueError("ambiguous")
        key = _key(label, len(fields) + 1, {f["key"] for f in fields})
        if not kind:
            kind = _suggested(re.sub(r"\(.*?\)", "", label))
            if kind == "text":
                self.guessed.add(key)
        self.fresh.add(key)
        fields.append({"key": key, "label": label, "type": kind, **({"options": choices} if choices else {})})
        return fields[-1]

    # -- widgets

    def _spec(self, text: str, shown: bool = False):
        """The widget ``text`` describes, or None when it reads like a field."""
        plain = re.sub(r"\b(?:check list|to-?do list)\b", "checklist", text, flags=re.I)
        if shown and (m := re.fullmatch(r"total (?!of\b)(.+)", plain, re.I)):
            plain = "total of " + m[1]
        m = _WIDGET.fullmatch(plain)
        if not m:
            return None
        word, pre, of, by = m["word"].lower(), m["pre"], m["of"], m["by"]
        counted = word in ("summary", "total", "count", "counter", "tally") and (of or by)
        if word in _WEAK and not (shown or m["view"] or counted):
            return None
        if pre:
            *rest, style = pre.split(" ")
            if style.lower() in _OTHER_STYLES:
                raise ValueError("unsupported")
            if style.lower() in _PLAIN_STYLES:
                pre = " ".join(rest) or None
        return {"type": _KINDS[word], "word": word, "pre": pre, "of": of, "by": by, "text": text}

    def _fit(self, kind: str, field) -> str:
        """The key of ``field``, or of the only one that fits a ``kind`` widget."""
        allowed = schema.WIDGETS[kind][0]
        if field is None:
            found = [f for f in self.doc["fields"] if f["type"] in allowed]
            if len(found) > 1:
                raise ValueError("ambiguous")
            if not found and kind not in _ADDED:
                raise ValueError("needs_options" if kind == "board" else "needs_fields")
            field = found[0] if found else self._add_field(*_ADDED[kind])
        elif field["type"] not in allowed:
            if field["key"] not in self.guessed:
                raise ValueError("ambiguous")
            if kind == "board":
                raise ValueError("needs_options")
            field["type"] = allowed[0]
            self.guessed.discard(field["key"])
        return field["key"]

    def _quiz(self) -> dict:
        question, answer = self._find("question"), self._find("answer")
        if not (question and answer):
            texts = [f for f in self.doc["fields"] if f["type"] == "text"]
            if not texts:
                texts = [self._add_field("Question", "text"), self._add_field("Answer", "text")]
            if len(texts) != 2:
                raise ValueError("ambiguous")
            question, answer = texts
        return {"field": question["key"], "group": answer["key"]}

    def _widget(self, spec: dict, heading: bool = False) -> dict:
        """``heading``: the widget comes from the Space's own name, whose other words need not name a field."""
        kind, pre, of, by = spec["type"], spec["pre"], spec["of"], spec["by"]
        if by and kind not in ("chart", "board"):
            raise ValueError("unsupported")
        own = self._name(spec["text"], 12)[:schema.MAX_TITLE] if (pre or of) and not heading else None
        if kind in ("table", "form"):
            return {"type": kind, "title": own or ("All entries" if kind == "table" else "Add entry")}
        if kind == "quiz":
            return {"type": kind, "title": own or "Quiz", **self._quiz()}
        if spec["word"] == "count":
            return {"type": kind, "title": own or "Total entries"}
        named = (by or pre) if kind == "board" else (of or pre)
        field = self._find(named) if named else None
        exact = kind in ("chart", "summary", "counter") and not heading
        if named and not field and (exact or (kind == "board" and by)) or (exact and pre and of):
            raise ValueError("ambiguous")
        if kind == "summary" and not field and spec["word"] != "total":
            return {"type": kind, "title": "Total entries"}
        out = {"type": kind, "title": "", "field": self._fit(kind, field)}
        label = next(f["label"] for f in self.doc["fields"] if f["key"] == out["field"])
        title = {"board": f"{label} board", "summary": f"Total {label[0].lower()}{label[1:]}",
                 "progress": f"{label} progress"}.get(kind, label)
        if kind == "chart" and by:
            group = self._find(by)
            if not group or group["type"] not in schema.WIDGETS["chart"][2]:
                raise ValueError("ambiguous")
            out["group"] = group["key"]
            title = f"{label} by {group['label'][0].lower()}{group['label'][1:]}"
        elif own and (kind == "board" and of or not field):
            title = own
        out["title"] = title[:schema.MAX_TITLE].strip()
        return out

    def _same(self, widget: dict):
        """The position of a widget that already shows the same thing."""
        what = [widget.get(name) for name in ("type", "field", "group")]
        return next((i for i, w in enumerate(self.doc["widgets"])
                     if [w.get(name) for name in ("type", "field", "group")] == what), None)

    def _show(self, spec: dict, heading: bool = False) -> None:
        widget = self._widget(spec, heading)
        if self._same(widget) is None:
            self.doc["widgets"].append(widget)

    def _items(self, text: str, shown: bool = False) -> tuple:
        """The (fields, widgets) of a list, not yet added."""
        fields, specs = [], []
        if not shown:
            text = _FIELD_WORD.sub("", text, count=1) if _FIELD_WORD.match(text) else text
        for item in _ITEM.split(text):
            item = item.strip(" ,")
            item = _ARTICLES.sub("", item, count=1) if _ARTICLES.match(item) else item
            if m := re.match(r"(?:new )?(?:field|column)s? (?:called|named|for) ", item, re.I):
                item = item[m.end():]
            if not item:
                continue
            spec = self._spec(item, shown)
            if spec:
                if _STRAY.search(item):   # "without a table"; a field's own name is checked in _name
                    raise ValueError("ambiguous")
                specs.append(spec)
            elif shown:
                raise ValueError("ambiguous")
            else:
                fields.append(self._field(item))
        return fields, specs

    def _take(self, items: tuple) -> None:
        for field in items[0]:
            self._add_field(*field)
        for spec in items[1]:
            if self.later is None:
                self._show(spec)
            else:
                self.later.append(spec)

    # -- changes

    def _locate(self, text: str) -> tuple:
        """("field", field) or ("widget", position) for the one part of the Space that ``text`` names."""
        text = _ARTICLES.sub("", text, count=1) if _ARTICLES.match(text) else text
        if field := self._find(text, exact=True):
            return "field", field
        widgets = self.doc["widgets"]
        found = [i for i, w in enumerate(widgets) if _words(w["title"]) == _words(self._open(text))]
        if not found and (spec := self._spec(text, shown=True)):
            found = [i for i, w in enumerate(widgets) if w["type"] == spec["type"]]
            for name in filter(None, (spec["pre"], spec["of"], spec["by"])):
                field = self._find(name)
                found = [i for i in found if field and field["key"] in (widgets[i].get("field"), widgets[i].get("group"))]
        if len(found) == 1:
            return "widget", found[0]
        if not found and (field := self._find(text)):
            return "field", field
        raise ValueError("ambiguous")

    def _rename(self, text: str, name: str) -> None:
        what, part = self._locate(text)
        name = self._name(name)
        if what == "widget":
            self.doc["widgets"][part]["title"] = name
            return
        if any(f is not part and f["label"].casefold() == name.casefold() for f in self.doc["fields"]):
            raise ValueError("ambiguous")
        part["label"] = name

    def _view(self, text: str) -> int:
        """The position of the widget ``text`` names; a field can't be removed, replaced or moved."""
        what, part = self._locate(text)
        if what == "field":
            raise ValueError("would_lose_data")
        return part

    def _remove(self, text: str) -> None:
        for item in _ITEM.split(text):
            choice = re.fullmatch(r"(.+) from (.+)", item, re.I)
            if choice and (field := self._find(choice[2])) and field["type"] == "enum":
                raise ValueError("would_lose_data")
            del self.doc["widgets"][self._view(item)]

    def _replace(self, old: str, new: str) -> None:
        at = self._view(old)
        fields, specs = self._items(new, shown=True)
        if len(specs) != 1:
            raise ValueError("ambiguous")
        widget = self._widget(specs[0])
        if self._same(widget) not in (None, at):
            raise ValueError("ambiguous")
        self.doc["widgets"][at] = widget

    def _add_choices(self, text: str, target: str) -> None:
        field = self._find(re.sub(r"\s+(?:options?|choices?|list)$", "", target, flags=re.I))
        if not field or field["type"] != "enum":
            raise ValueError("ambiguous")
        text = re.sub(r"^(?:(?:an?|the|new)\s+)*(?:(?:options?|choices?)\s+)?|(?:\s+as)?(?:\s+an?)?\s+(?:options?|choices?)$", "",
                      text, flags=re.I)
        for name in _ITEM.split(text):
            name = self._name(name)
            if name.casefold() in (option.casefold() for option in field["options"]):
                raise ValueError("ambiguous")
            field["options"].append(name)

    def _describe(self, text: str, meaning: str) -> None:
        """"Stage can be new, won or lost", "Weight is a number"."""
        stated = self._type(meaning)
        if not stated:
            raise ValueError("unsupported")
        field = self._find(text, exact=True)
        if not field:
            self._add_field(self._name(_ARTICLES.sub("", text, count=1) if _ARTICLES.match(text) else text), *stated)
            return
        if field["key"] not in self.fresh:
            raise ValueError("would_lose_data")
        self.guessed.discard(field["key"])
        field.pop("options", None)
        field["type"] = stated[0]
        if stated[1]:
            field["options"] = stated[1]

    def _change(self, clause: str) -> None:
        """Apply one clause after the first of a new Space, or any clause of a revision."""
        clause = _LEAD.sub("", clause, count=1) if _LEAD.match(clause) else clause

        def says(pattern: str):
            return re.fullmatch(pattern, clause, re.I)

        if m := says(r"(?:call|name|title) (?:it|this|the space) (.+)|"
                     r"(?:rename|change) (?:it|this|(?:the|this) (?:space|title|(name))) to (.+)"):
            if m[2] and self._find("name", exact=True):
                raise ValueError("ambiguous")
            self.doc["title"] = self._title(m[1] or m[3])
        elif m := says(r"rename (.+?) (?:to|as) (.+)"):
            self._rename(m[1], m[2])
        elif m := says(r"(?:remove|delete|drop|hide) (.+)"):
            self._remove(m[1])
        elif m := says(r"(?:replace|swap) (.+?) (?:with|for) (.+)|(?:change|turn) (.+?) (?:into|to) (.+)"):
            self._replace(m[1] or m[3], m[2] or m[4])
        elif m := says(r"move (.+?) (?:to )?(?:the )?(?:(top|first|start|beginning)|bottom|last|end)"):
            widget = self.doc["widgets"].pop(self._view(m[1]))
            self.doc["widgets"].insert(0 if m[2] else len(self.doc["widgets"]), widget)
        elif m := says(r"(?:show|display)(?: (?:it|this|them|everything))?(?: (?:as|with|in))? (.+)"):
            self._take(self._items(m[1], shown=True))
        elif m := says(r"(?:add|include) (.+) to (.+)"):
            if re.fullmatch(rf"(?:it|this|(?:(?:the|this|my) )?(?:{_GENERIC}|form|table|list|fields))", m[2], re.I):
                self._take(self._items(m[1]))
            else:
                self._add_choices(m[1], m[2])
        elif m := says(r"(?:add|include|track) (.+)"):
            self._take(self._items(m[1]))
        elif m := says(r"(?:(?:the )?(?:fields?|columns?)(?: are| should be)?|(?:it )?(?:has|have|needs)|"
                       r"each (?:entry|item|row) has) (.+)"):
            if self.example:   # the request lists its own fields after all
                self.doc["fields"], self.doc["widgets"] = [], []
                self.example = False
            self._take(self._items(m[1]))
        elif m := says(r"(.+?) (?:can be|should be|is one of|is either|is|are)(?: one of)? (.+)"):
            self._describe(m[1], m[2])
        else:
            raise ValueError("unsupported")

    # -- a new Space

    def _heading(self, text: str) -> dict | None:
        """Read the first clause; returns the widget the Space's own name asks for ("grocery checklist")."""
        text = _LEAD.sub("", text, count=1) if _LEAD.match(text) else text
        if _ASKING.match(text) or re.match(rf"{_VERBS}\s", text, re.I) and not _TRACK.match(text):
            raise ValueError("unsupported")
        verb = _TRACK.match(text) or _CREATE.match(text)
        tracking = _TRACK.match(text) is not None
        text = text[verb.end():] if verb else text
        if (m := re.fullmatch(r"([^:,]+?)\s*:\s*(.+)", text)) and not _JOIN.search(m[1] + " "):
            text = f"{m[1]} with {m[2]}"
        joins = list(_JOIN.finditer(text))
        starts = [0, *(m.end() for m in joins)]
        ends = [*(m.start() for m in joins), len(text)]
        parts = [(m.lastgroup, text[a:b]) for m, a, b in zip(joins, starts[1:], ends[1:])]
        name = text[:ends[0]]
        if tracking:
            parts.insert(0, ("purpose", name))
            name = ""
        name = _ARTICLES.sub("", name, count=1) if _ARTICLES.match(name) else name
        name = re.sub(r"^(?:(?:new|simple|small)\s+)+", "", name, flags=re.I)
        called = None
        if m := re.fullmatch(r"(.*?)\s*\b(?:called|named|titled) (.+)", name, re.I):
            name, called = m[1], m[2]
        if m := re.fullmatch(rf"{_GENERIC}(?: for (.+))?", name, re.I):
            name = m[1] or ""
        named = called or name
        kind = re.sub(rf"\s+{_GENERIC}$", "", name, flags=re.I)   # "flashcards space"
        heading = self._spec(kind) or (self._spec(kind, shown=True) if re.search(r"\blist$", kind, re.I) else None)
        read = [(kind, chunk, self._items(chunk, kind == "shown") if kind != "purpose" else None) for kind, chunk in parts]
        listed = any(items and items[0] for _, _, items in read)
        for kind, chunk, items in read:
            if kind == "purpose" and not listed:
                if len(_ITEM.split(chunk)) > 1 or named:
                    items = self._items(chunk)
                named = named or chunk
            elif kind == "purpose":
                named = named or chunk   # with its own list of fields, a purpose only describes the Space
            if items:
                self._take(items)
        if named:
            self.doc["title"] = self._title(named)
        topics = [topic for topic, words in _TOPICS if re.fullmatch(words, self.doc["title"], re.I)]
        if topics and not self.doc["fields"]:
            base = templates.example(topics[0])
            self.doc["fields"], self.doc["widgets"] = base["fields"], base["widgets"]
            self.example = True
        return heading

    def create(self) -> dict:
        self.later = []
        heading = self._heading(self.clauses[0])
        for clause in self.clauses[1:]:
            self._change(clause)
        built_in = self.example
        kinds = [spec["type"] for spec in self.later]
        if not self.doc["fields"] and (heading and heading["type"] in ("checklist", "table") or "checklist" in kinds):
            self._add_field("Name", "text")
        if heading and not built_in:
            self._show(heading, heading=True)
        for spec in self.later:
            self._show(spec)
        if not self.doc["fields"]:
            raise ValueError("needs_fields")
        shown = [w["type"] for w in self.doc["widgets"]]
        if not set(shown) - {"form"}:
            self.doc["widgets"].insert(0, {"type": "table", "title": "All entries"})
        if "form" not in shown:
            self.doc["widgets"].append({"type": "form", "title": "Add entry"})
        return schema.validate(self.doc)

    def revise(self) -> dict:
        for clause in self.clauses:
            self._change(clause)
        return schema.validate(self.doc)


# Exact, bare topics only. Never discard a requested field or action by guessing a template.
_STARTERS = {
    "job applications": "Track job applications with company, role, stage (Applied, Interview, Offer, Closed) and follow-up date",
    "home renovation expenses": "Track home renovation expenses with item, contractor, amount (money) and date",
}


def _starter(text: str) -> str:
    topic = text.strip().rstrip(".?!")
    if lead := _LEAD.match(topic):
        topic = topic[lead.end():]
    topic = re.sub(r"^(?:(?:make|create|build|draft) (?:me )?)?(?:a )?(?:tracker|space) (?:for|to track) ",
                   "", topic, count=1, flags=re.I)
    for pattern in (_TRACK, _ARTICLES):
        if prefix := pattern.match(topic):
            topic = topic[prefix.end():]
    return _STARTERS.get(topic.lower(), text)


def build(text: str, current: dict | None = None) -> dict:
    """The definition ``text`` asks for: a new one, or ``current`` revised."""
    base = None if current is None else schema.validate(current)
    if type(text) is not str or not text.strip():
        raise ValueError("unsupported")
    if len(text) > MAX_REQUEST:
        raise ValueError("limit")
    if secrets.contains(text):
        raise ValueError("secret")
    if re.search(f"[{_QUOTE}{_BRACKET}{_END}]", text) or not schema.inert(re.sub(r"[\r\n\t]", " ", text)):
        raise ValueError("unsupported")
    if base is None:
        draft = _Draft(_starter(text), {"schema": CONTRACT, "title": "New space", "fields": [], "widgets": []})
        if not draft.clauses:
            raise ValueError("unsupported")
        return draft.create()
    draft = _Draft(text, schema.validate(base))
    out = draft.revise()
    if out == base:
        raise ValueError("no_change")
    return out
