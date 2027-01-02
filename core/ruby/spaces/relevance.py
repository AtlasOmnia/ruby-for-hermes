"""Which headlines of a Tech News Space matter to its owner, and why, decided here from fixed rules.

:func:`highlights` is the only entry point. It uses two things: the topics the owner typed (``interests``) and topics
that at least :data:`MIN_SAVED` of their bookmarks share. It is a pure function: it reads no file, clock, setting or
network, calls no model, keeps nothing and logs nothing.

A reason says what the match rests on and what is worth checking. It is put together from fixed wording in this file;
the only outside text in it is the owner's own topic. A headline, summary or bookmark is matched but never quoted. What
the owner builds is not known, so a reason says "if". Words that are ambiguous on their own (Ruby, Swift, Windows) count
only next to a word that settles the meaning. A doubtful match is left out, and no match is an empty list.
"""
from __future__ import annotations

import re
import unicodedata
from typing import NamedTuple

MAX_HIGHLIGHTS, MAX_INTERESTS = 3, 8
MIN_INTEREST, MAX_INTEREST = 2, 48
MIN_SAVED = 2                                         # one bookmark is not yet a pattern
MAX_STORIES, MAX_SAVED, MAX_TITLE, MAX_SUMMARY = 60, 200, 200, 400
MAX_REASON = 220
_ID = re.compile(r"[0-9a-f]{64}", re.ASCII)


class Term(NamedTuple):
    shown: str                                        # how a reason names it; never the story's own text
    pattern: re.Pattern
    near: re.Pattern | None                           # must also occur in the headline or summary


class Topic(NamedTuple):
    name: str
    aliases: tuple[str, ...]                          # what an owner may call it, as _words() spells it
    project: str                                      # "if ..."
    check: str                                        # "check ..."
    terms: tuple[Term, ...]
    broad: bool = False                               # too common for a passing mention or a bookmark to mean much


def _bounded(pattern: str) -> re.Pattern:
    return re.compile(rf"(?<!\w)(?:{pattern})(?![\w+#])")


def _term(shown: str, pattern: str = "", near: str = "") -> Term:
    """``pattern`` is case-sensitive unless it says ``(?i:...)``; without one, ``shown`` itself in any case."""
    return Term(shown, _bounded(pattern or f"(?i:{re.escape(shown)}s?)"), _bounded(near) if near else None)


_AI = (r"A\.?I\.?|LLMs?|(?i:artificial intelligence|machine learning|(?:large |small )?language models?|chatbots?"
       r"|openai|chatgpt|anthropic|deepmind|hugging face|mistral|inference)|Llama|Qwen")
_CODE = (r"(?i:programming|developers?|compilers?|interpreters?|source code|codebases?|coding|open[- ]source"
         r"|frameworks?|librar(?:y|ies)|packages?|language (?:version|release|team)|programmers?)")
_MODEL = r"(?:AI|LLMs?|(?i:models?|chatbots?))"
_HERE = r"(?i:locally|offline|on[- ]device|on (?:your|a) (?:own )?(?:laptop|pc|mac|phone|computer))"

TOPICS = (
    Topic("AI", ("ai", "artificial intelligence", "machine learning", "ml", "llm", "llms", "generative ai", "gen ai"),
          "a project of yours uses AI", "model, limit and usage-term changes",
          (_term("AI", r"A\.?I\.?"), _term("language models", r"LLMs?|(?i:(?:large |small )?language models?)"),
           _term("OpenAI"), _term("ChatGPT"), _term("Anthropic"), _term("DeepMind"),
           _term("chatbots", r"(?i:chatbots?)"),
           _term("machine learning"), _term("artificial intelligence"), _term("Claude", r"Claude", _AI),
           _term("Gemini", r"Gemini", _AI + "|Google")), broad=True),
    Topic("local models", ("local models", "local model", "local ai", "local llm", "local llms", "on device ai",
                           "on device models", "offline ai", "edge ai", "open weight models", "open weights", "ollama",
                           "llama.cpp", "lm studio", "self hosted ai", "private ai", "small language models"),
          "you run models yourself", "the license, size and hardware needs",
          (_term("Ollama"), _term("llama.cpp"), _term("LM Studio"), _term("GGUF", "GGUF"),
           _term("local models", r"(?i:local(?:ly[- ]run)? models?)", _AI),
           _term("local AI", r"(?i:local(?:ly[- ]run)?) (?:AI|LLMs?)(?: models?)?"),
           _term("on-device AI", r"(?i:on[- ]device) (?:AI|LLMs?|(?i:inference|(?:language )?models?))"),
           _term("open-weight models", r"(?i:open[- ]weights?)", _AI),
           _term("running AI locally", r"(?i:runs?|running) (?:[\w.-]+ ){0,3}" + _MODEL + " " + _HERE
                 + "|" + _MODEL + r" (?i:(?:that |which )?(?:runs?|running)) " + _HERE))),
    Topic("AI agents", ("ai agents", "ai agent", "agents", "agentic ai", "agentic", "mcp", "personal agents",
                        "ai assistants", "ai assistant", "personal assistants", "personal assistant"),
          "you build or use agents", "what it can access and how it is limited",
          (_term("AI agents", r"(?:AI|LLM) (?i:agents?)|(?i:agentic)"), _term("Model Context Protocol"),
           _term("MCP", "MCP", _AI + r"|(?i:protocol|servers?)"), _term("AI assistants", r"AI (?i:assistants?)"))),
    Topic("AI coding tools", ("ai coding", "ai coding tools", "coding agents", "coding agent", "vibe coding",
                              "claude code", "copilot", "github copilot", "codex", "cursor"),
          "you code with AI help", "what changes in your tools, limits or review steps",
          (_term("Claude Code", "Claude Code"), _term("GitHub Copilot"), _term("Codex", "Codex", _AI + "|" + _CODE),
           _term("Cursor", "Cursor", _AI), _term("vibe coding", r"(?i:vibe[- ]cod(?:ing|ed|ers?))"),
           _term("AI coding", r"AI[- ](?i:cod(?:e|ing)|programming)"),
           _term("coding agents", r"(?i:coding (?:agents?|assistants?))"))),
    Topic("iOS", ("ios", "ipados", "ios app", "ios apps", "iphone app", "iphone apps", "app store"),
          "you make iOS apps", "SDK, App Review and supported-version changes",
          (_term("iOS", r"iOS"), _term("iPadOS"), _term("the App Store", r"App Store", r"Apple|iOS|iPhones?|iPads?"),
           _term("Xcode"), _term("SwiftUI"), _term("TestFlight"),
           _term("iPhone apps", r"(?i:iphone) (?i:apps?|software|developers?)"))),
    Topic("iPhone", ("iphone", "iphones"), "you use or build for iPhone", "which models and versions it covers",
          (_term("iPhone", r"(?i:iphones?)"),)),
    Topic("Android", ("android", "android app", "android apps"), "you use or build for Android",
          "which versions and devices it covers",
          (_term("Android", r"Android"), _term("Google Play"), _term("Jetpack Compose"))),
    Topic("macOS", ("macos", "mac", "macs", "mac app", "mac apps", "macbook", "macbooks"),
          "you use or build for the Mac", "which Macs and macOS versions it covers",
          (_term("macOS"), _term("MacBook"), _term("Mac mini", r"Mac [Mm]ini"),
           _term("Mac", r"(?<!Big )Macs?", r"Apple|(?i:macos|apps?|desktops?)|M\d"))),
    Topic("Windows", ("windows", "windows app", "windows apps", "microsoft windows"), "you use or build for Windows",
          "which Windows versions it covers",
          (_term("Windows", r"Windows 1\d"), _term("Windows", r"Windows", r"Microsoft|PCs?|Copilot|Surface"))),
    Topic("Linux", ("linux", "ubuntu", "debian", "fedora"), "you run Linux",
          "which distributions and versions it covers",
          (_term("Linux"), _term("Ubuntu"), _term("Debian"), _term("SteamOS"))),
    Topic("Python", ("python",), "you write Python", "version, package and compatibility changes",
          (_term("Python", r"Python 3(?:\.\d+)?"), _term("PyPI"), _term("PyTorch"),
           _term("Python", r"Python", _CODE + r"|PyPI|(?i:scripts?)"))),
    Topic("Ruby", ("ruby", "ruby on rails", "rails", "rubygems"), "you write Ruby",
          "version, gem and compatibility changes",
          (_term("Ruby on Rails"), _term("RubyGems"), _term("Ruby", r"Ruby [34]\.\d+"),
           _term("Ruby", r"Ruby", _CODE + r"|RubyGems|(?i:gems? (?:release|version|maintainers?))|Rails"))),
    Topic("JavaScript", ("javascript", "typescript", "js", "node", "node.js", "nodejs", "react", "react native", "npm",
                         "web development", "web dev", "web apps", "web app", "frontend", "front end"),
          "you build for the web", "framework, package and browser-support changes",
          (_term("JavaScript"), _term("TypeScript"), _term("Node.js"), _term("React Native", "React Native"),
           _term("Next.js"), _term("npm", r"npm"), _term("WebAssembly"),
           _term("React", r"React", r"(?i:javascript|frameworks?|front[- ]?end)"),
           _term("web development", r"(?i:web (?:develop(?:ment|ers?)|apps?))"))),
    Topic("Rust", ("rust", "rustlang"), "you write Rust", "toolchain, crate and compatibility changes",
          (_term("Rust", r"Rust", _CODE + r"|(?i:crates?|cargo|memory[- ]safe(?:ty)?|kernel|rewrit(?:e|es|ten))"),)),
    Topic("Swift", ("swift", "swiftui"), "you write Swift", "toolchain, API and compatibility changes",
          (_term("SwiftUI"), _term("Swift", r"Swift [56]\.\d+"),
           _term("Swift", r"(?<!Taylor )Swift", r"(?i:programming|compilers?|xcode|swiftui|source code)"))),
    Topic("Go", ("go", "golang"), "you write Go", "toolchain, module and compatibility changes",
          (_term("Golang"), _term("Go", r"Go 1\.\d+|Go (?:programming|language|developers?|compiler)"))),
    Topic("robotics", ("robotics", "robot", "robots", "humanoids", "humanoid robots", "ros"),
          "you work on robots", "which hardware, tasks and safety limits it covers",
          (_term("robotics"), _term("humanoids", r"(?i:humanoids?)"), _term("robots", r"(?i:robots?(?! vacuums?))"),
           _term("Boston Dynamics"))),
    Topic("drones", ("drones", "drone", "quadcopters"), "you fly or build drones",
          "flight rules and supported hardware",
          (_term("drones", r"(?i:drones?)"), _term("DJI", "DJI"))),
    Topic("smart home", ("smart home", "home automation", "home assistant", "homekit", "matter", "iot"),
          "you automate a home", "device support and cloud requirements",
          (_term("smart home", r"(?i:smart[- ]homes?)"), _term("Home Assistant", "Home Assistant"), _term("HomeKit"),
           _term("Zigbee"),
           _term("Matter", r"Matter(?:[- ](?:compatible|certified|enabled|support|standard|protocol))"),
           _term("smart home devices",
                 r"(?i:robot vacuums?|smart (?:locks?|lights?|bulbs?|speakers?|thermostats?|plugs?|displays?))"))),
    Topic("maker electronics", ("raspberry pi", "arduino", "esp32", "microcontrollers", "electronics", "maker",
                                "embedded", "hardware hacking"),
          "you build with small boards", "board support, price and availability",
          (_term("Raspberry Pi"), _term("Arduino"), _term("ESP32"),
           _term("microcontrollers", r"(?i:microcontrollers?)"),
           _term("single-board computers", r"(?i:single[- ]board computers?)"))),
    Topic("3D printing", ("3d printing", "3d printer", "3d printers", "3d print"), "you print parts",
          "which printers and materials it covers",
          (_term("3D printing", r"(?i:3d[- ]print(?:s|ers?|ing|ed|able)?)"), _term("Bambu Lab"),
           _term("Prusa", "Prusa"))),
    Topic("security", ("security", "cybersecurity", "cyber security", "infosec", "hacking"),
          "you look after accounts or servers", "what is affected and how it is fixed",
          (_term("ransomware"), _term("malware"), _term("phishing"), _term("cybersecurity"),
           _term("vulnerabilities", r"(?i:vulnerabilit(?:y|ies)|zero[- ]days?|security (?:flaws?|bugs?|holes?))"),
           _term("a data breach", r"(?i:data breach(?:es)?)"),
           _term("hacking", r"(?i:hack(?:ed|ers?|ing)|cyber-?attacks?)"))),
    Topic("privacy", ("privacy", "data privacy", "online privacy", "encryption", "surveillance"),
          "you handle personal data", "what data is involved and your options",
          (_term("privacy"), _term("surveillance"), _term("facial recognition"),
           _term("encryption", r"(?i:(?:end-to-end )?encrypt(?:ion|ed))"))),
    Topic("open source", ("open source", "open source software", "foss", "oss"),
          "you use or publish open source", "the license and who maintains it",
          (_term("open source", r"(?i:open[- ]sourc(?:e|es|ed|ing))"),)),
    Topic("self-hosting", ("self hosting", "self hosted", "homelab", "home lab", "home server", "nas"),
          "you host things at home", "hardware needs, updates and remote access",
          (_term("self-hosting", r"(?i:self[- ]host(?:ed|ing))"), _term("homelabs", r"(?i:home ?labs?)"),
           _term("home servers", r"(?i:home servers?)"), _term("NAS", r"NAS"), _term("Synology"), _term("Proxmox"),
           _term("Raspberry Pi"))),
    Topic("cloud", ("cloud", "cloud computing", "devops", "aws", "azure", "google cloud", "kubernetes", "docker",
                    "infrastructure"),
          "you run cloud services", "region, limit and cost changes",
          (_term("AWS", r"AWS|Amazon Web Services"), _term("Azure", "Azure"), _term("Google Cloud"),
           _term("Kubernetes"),
           _term("Docker", "Docker"),
           _term("cloud services", r"(?i:cloud (?:computing|services?|providers?|outages?))"))),
    Topic("databases", ("databases", "database", "postgres", "postgresql", "sqlite", "mysql", "sql"),
          "you run a database", "version, migration and license changes",
          (_term("PostgreSQL", r"(?i:postgres(?:ql)?)"), _term("SQLite"), _term("MySQL"), _term("MongoDB"),
           _term("databases", r"(?i:databases?)"))),
    Topic("voice", ("voice", "voice ai", "speech", "speech recognition", "text to speech", "tts", "voice assistants",
                    "voice assistant", "dictation", "siri", "alexa"),
          "you use or build voice tools", "languages, latency and where audio goes",
          (_term("speech recognition"), _term("text-to-speech", r"(?i:text[- ]to[- ]speech)"),
           _term("voice AI", r"(?i:voice) AI|AI (?i:voices?)|(?i:voice (?:assistants?|clon(?:e|es|ing)|mode|agents?))"),
           _term("Siri", "Siri"), _term("Alexa", "Alexa"))),
    Topic("chips", ("chips", "gpu", "gpus", "semiconductors", "processors", "nvidia", "cpus"),
          "you buy or rent compute", "performance, supply and software support",
          (_term("Nvidia"), _term("GPUs", r"(?i:gpus?)"), _term("TSMC"),
           _term("semiconductors", r"(?i:semiconductors?)"),
           _term("AI chips", r"AI (?i:chips?|accelerators?)"), _term("processors", r"(?i:processors?|chip ?makers?)"))),
    Topic("gaming",
          ("gaming", "games", "video games", "game development", "game dev", "xbox", "playstation", "nintendo"),
          "you play or make games", "which platforms and dates it covers",
          (_term("video games", r"(?i:video ?games?|game (?:developers?|studios?|engines?))"), _term("Xbox"),
           _term("PlayStation"), _term("Nintendo"), _term("Steam Deck", "Steam Deck"))),
    Topic("wearables", ("wearables", "wearable", "smartwatch", "smartwatches", "apple watch", "smart ring"),
          "you use or build for wearables", "device support and where the data goes",
          (_term("wearables", r"(?i:wearables?)"), _term("smartwatches", r"(?i:smart ?watch(?:es)?)"),
           _term("Apple Watch"),
           _term("Fitbit"), _term("Garmin"), _term("smart rings", r"(?i:smart rings?)"),
           _term("smart glasses", r"(?i:smart ?glasses)"))),
    Topic("AR and VR", ("ar", "vr", "xr", "ar vr", "ar/vr", "augmented reality", "virtual reality", "mixed reality",
                        "vision pro", "visionos", "smart glasses"),
          "you use or build for headsets", "device support and developer access",
          (_term("virtual reality"), _term("augmented reality"), _term("mixed reality"),
           _term("Vision Pro", "Vision Pro"),
           _term("visionOS"), _term("Meta Quest", "Meta Quest"), _term("VR", "VR"), _term("XR", "XR"),
           _term("smart glasses", r"(?i:smart ?glasses)"))),
    Topic("electric vehicles", ("electric vehicles", "electric cars", "electric car", "ev", "evs"),
          "you drive or plan to buy an EV", "range, charging and price",
          (_term("EVs", r"EVs?"), _term("electric vehicles", r"(?i:electric (?:vehicles?|cars?|trucks?|suvs?))"),
           _term("Rivian"))),
    Topic("spaceflight", ("space", "spaceflight", "space exploration", "rockets", "satellites", "nasa", "spacex"),
          "you plan around missions", "the schedule and what was confirmed",
          (_term("NASA", "NASA"), _term("SpaceX"), _term("spacecraft"),
           _term("rockets", r"(?i:rockets?)", r"NASA|SpaceX"
                 r"|(?i:orbit(?:al)?|satellites?|spacecraft|launch pad|astronauts?)"),
           _term("satellites", r"(?i:satellites?)"))),
    Topic("startups", ("startups", "startup", "start ups", "start up", "venture capital", "vc", "founders", "funding"),
          "you run or back a company", "who it competes with and what buyers pay for",
          (_term("startups", r"(?i:start-?ups?)"), _term("Y Combinator"), _term("venture capital"),
           _term("a funding round", r"(?i:(?:seed|funding) rounds?|series [a-h])")), broad=True),
)
_ALIASES = {tuple(alias.split()): topic for topic in TOPICS for alias in topic.aliases}
_LONGEST = max(map(len, _ALIASES))
#: words that say nothing about the subject: "my iOS app project" is iOS, and "new tech" is no topic at all
_FILLER = frozenset("""
    a an and app apps article articles best build building code coding company companies cool development dev
    developer developers device devices everything for gadget gadgets hobby i idea ideas in industry innovation
    interesting latest my new news of on online or our personal plugin plugins product products programming project
    projects side software stories stuff tech technology the things tool tools topic topics trends update updates us
    with work world it is at to by as be do go he if me no so up we am all any how now off out own per see too was who
    why you your about from that this what when which today""".split())

#: headline wording -> what to look at; the first that fits wins. ``{p}`` and ``{c}`` are the topic's own clauses.
_ANGLES = tuple((_bounded(pattern), text) for pattern, text in (
    (r"(?i:vulnerabilit(?:y|ies)|zero[- ]days?|exploit(?:s|ed)?|malware|ransomware|data breach(?:es)?|hacked"
     r"|security (?:flaws?|bugs?|holes?|updates?|patch(?:es)?))",
     "Security comes up: if {p}, check whether anything you use is affected."),
    (r"(?i:discontinu(?:e|es|ed|ing)|deprecat(?:e|es|ed|ing|ion)|shut(?:s|ting)? down"
     r"|(?:end|drop)(?:s|ed|ping|ing)? support|end of (?:life|support)|sunset(?:s|ting))",
     "Something may be going away: if {p}, check whether you depend on it."),
    (r"(?i:lawsuits?|sues?|sued|suing|court|judge|antitrust|regulat(?:ors?|ions?|ory)|bans?|banned)",
     "A legal or policy issue comes up: if {p}, watch for rules that limit your plans."),
    (r"(?i:pric(?:e|es|ed|ing)|subscriptions?)", "Pricing comes up: if {p}, compare it with your budget."),
    (r"(?i:funding|valuation|acquir(?:e|es|ed|ing)|acquisition|merger|raises? [$€£]\S+|series [a-h])",
     "Funding or a deal comes up: if {p}, check whether a tool you rely on is involved."),
    (r"(?i:stud(?:y|ies)|researchers?|benchmarks?)",
     "It points to research: if {p}, check the test conditions before relying on it."),
    (r"(?i:(?:releas|launch|unveil|introduc)(?:e|es|ed)?|rolls? out|rolling out|now available|betas?|updates?|updated)"
     r"(?! (?:an? )?(?i:investigations?|probes?|inquiry|attacks?|campaigns?|reviews?|lawsuits?))",
     "It reads like a launch or update: if {p}, check {c}.")))
_PLAIN = "If {p}, check {c}."
#: shopping posts name a product without saying anything about a project
_SHOPPING = _bounded(r"(?i:deals(?! with)|\d+% off|[$€£]\d+ off|discount(?:s|ed)?|coupons?|gift (?:guides?|ideas)"
                     r"|on sale|prime day|black friday|cyber monday)")


class _Interest(NamedTuple):
    text: str                                         # as the owner typed it
    topics: tuple[Topic, ...]                         # all of them have to match: "iOS security" is not all of security


class _Match(NamedTuple):
    basis: str                                        # what it rests on, so that one topic does not fill every place
    explicit: bool
    score: int
    published: int
    id: str
    reason: str


def highlights(stories: list, saved: list, interests: list) -> list[dict]:
    """At most :data:`MAX_HIGHLIGHTS` ``{"id", "reason"}`` for ``stories``, best first; anything malformed is skipped.

    Typed topics come before bookmarked ones, and a topic not shown yet before a second story on the same one. Then a
    headline match beats a mention in the summary, newer beats older, and the id decides. The order of the arguments'
    items makes no difference."""
    shown, kept = _stories(stories, MAX_STORIES), _stories(saved, MAX_SAVED)
    wanted = _interests(interests)
    tally = {topic.name: {sid for sid, (title, _, _) in kept.items() if _find(topic, title, title)}
             for topic in TOPICS if not topic.broad}
    matches = []
    for sid, (title, summary, published) in shown.items():
        if not _SHOPPING.search(title):
            found = _typed(wanted, title, summary) or ([] if sid in kept else _bookmarked(tally, title))
            if found:
                basis, explicit, score, reason = min(found, key=lambda m: (-m[2], m[0]))
                matches.append(_Match(basis, explicit, score + 5 * (len(found) - 1), published, sid, reason))
    out, used = [], {}
    while matches and len(out) < MAX_HIGHLIGHTS:
        best = min(matches, key=lambda m: (not m.explicit, used.get(m.basis, 0), -m.score, -m.published, m.id))
        matches.remove(best)
        used[best.basis] = used.get(best.basis, 0) + 1
        out.append({"id": best.id, "reason": best.reason})
    return out


# ---------------------------------------------------------------- input

def _stories(raw, limit: int) -> dict:
    """``{id: (title, summary, published)}``; the first of a repeated id counts."""
    out = {}
    for story in raw[:limit] if type(raw) is list else ():
        if type(story) is not dict:
            continue
        sid, title, summary, published = (story.get(key) for key in ("id", "title", "summary", "published"))
        if type(sid) is str and _ID.fullmatch(sid) and type(title) is str and type(published) is int:
            out.setdefault(sid, (_plain(title, MAX_TITLE),
                                 _plain(summary, MAX_SUMMARY) if type(summary) is str else "", published))
    return out


def _plain(text: str, limit: int) -> str:
    text = unicodedata.normalize("NFKC", text[:limit])[:limit]
    return " ".join(re.sub("[\u2010-\u2015]", "-", text).split())


def _interests(raw) -> list[_Interest]:
    out = {}
    for text in raw[:MAX_INTERESTS] if type(raw) is list else ():
        if type(text) is str and len(text) <= MAX_INTEREST:
            text = _plain(text, MAX_INTEREST)
            if _usable(text):
                topics = _topics(text)
                if topics:
                    out.setdefault(text.casefold(), _Interest(text, topics))
    return [out[key] for key in sorted(out)]


def _usable(text: str) -> bool:
    """A short plain name. Links, addresses, directives, hidden characters and key-like strings are ignored here even
    if the caller let them through, because a reason repeats the topic."""
    return MIN_INTEREST <= len(text) <= MAX_INTEREST \
        and all(unicodedata.category(c)[0] in "LMN" or c in " .+#&'’/-" for c in text) \
        and "//" not in text and not text.casefold().startswith("www.") \
        and not any(len(word) >= 16 and re.search(r"\d", word) for word in text.split())


def _words(text: str) -> list[str]:
    return text.casefold().replace("-", " ").split()


def _topics(text: str) -> tuple[Topic, ...]:
    """The known topics an interest names, if that is all it names; otherwise the interest as a phrase of its own."""
    words, found, at = _words(text), [], 0
    while at < len(words):
        for size in range(min(_LONGEST, len(words) - at), 0, -1):
            topic = _ALIASES.get(tuple(words[at:at + size]))
            if topic is not None:
                found += [topic] if topic not in found else []
                at += size
                break
        else:
            if words[at] not in _FILLER:
                return _phrase(text, words)
            at += 1
    return tuple(sorted(found, key=lambda t: t.broad)) if found else _phrase(text, words)


def _phrase(text: str, words: list[str]) -> tuple[Topic, ...]:
    letters = text.replace("-", " ").split()
    acronym = len(text) <= 5 and text.isalpha() and text.isupper()
    if not acronym and all(word in _FILLER for word in words):
        return ()
    if acronym or any(c.isupper() for word in letters for c in word[1:]):       # IT, LoRa: the capitals are the name
        pattern = r"[\s-]+".join(map(re.escape, letters)) + "s?"
    else:
        last = words[-1]
        if len(last) > 4 and last.isalpha() and last.endswith("s") and last[-2] not in "sui":
            words = [*words[:-1], last[:-1]]
        pattern = "(?i:" + r"[\s-]+".join(map(re.escape, words)) + ("s?)" if words[-1].isalpha() else ")")
    # A single word is matched in headlines only: in running text it is too often just a word.
    return (Topic(text, (), "this is part of your work", "what changes for it", (Term(text, _bounded(pattern), None),),
                  broad=len(words) == 1),)


# ---------------------------------------------------------------- matching

def _find(topic: Topic, text: str, whole: str) -> str | None:
    """How the first of the topic's terms in ``text`` is called, if ``whole`` has what it needs next to it."""
    return next((term.shown for term in topic.terms
                 if term.pattern.search(text) and (term.near is None or term.near.search(whole))), None)


def _typed(wanted: list[_Interest], title: str, summary: str) -> list[tuple]:
    found, whole = [], f"{title} . {summary}"
    for interest in wanted:
        named, passing = [], []
        for topic in interest.topics:
            shown = _find(topic, title, whole)
            if shown is None and (not topic.broad or len(interest.topics) > 1):
                shown = _find(topic, summary, whole)
                passing.append(shown)
            named.append(shown)
        if None in named:
            continue
        where = "headline" if not passing else "summary" if len(passing) == len(named) else "story"
        if where == "summary" and len(named) > 1:     # two passing mentions are not one subject
            continue
        others = [shown for shown in dict.fromkeys(named) if shown.casefold() not in interest.text.casefold()]
        basis = f"You follow “{interest.text}”"
        if others:
            basis += f"; the {where} mentions {others[0]}"
        elif passing:
            basis += f", which the {where} mentions"
        score = (100 if not passing else 60) + (0 if interest.topics[0].broad else 20)
        if _bounded(re.escape(interest.text.casefold())).search(title.casefold()):
            score += 50  # The owner's words outrank sibling products within one topic.
        found.append((interest.text.casefold(), True, score, _reason(basis, interest.topics[0], title)))
    return found


def _bookmarked(tally: dict, title: str) -> list[tuple]:
    found = []
    for topic in TOPICS:
        count = len(tally.get(topic.name, ()))
        if count >= MIN_SAVED and _find(topic, title, title):
            found.append((topic.name, False, min(count, 9),
                          _reason(f"You saved {count} other stories on {topic.name}", topic, title)))
    return found


def _reason(basis: str, topic: Topic, title: str) -> str:
    text = next((text for pattern, text in _ANGLES if pattern.search(title)), _PLAIN)
    return f"{basis}. {text.format(p=topic.project, c=topic.check)}"
