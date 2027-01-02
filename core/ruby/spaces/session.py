"""Ruby Spaces in chat: directions and drafts from the message text alone.

The host does not tell a plugin command who sent it: ``source`` names the person who created the session and
``session_key`` names the conversation. So this adapter takes neither. It cannot open the store, and saved Spaces are
reached only through the signed-in Controls page."""
from __future__ import annotations

import importlib
import json
import re

PAGE = "/api/plugins/ruby-controls/spaces/mobile"   # relative and the same for all: no id, token or account
MAX_TEXT = 4000
EXAMPLES = ("a subscription tracker with name, monthly cost and renewal date",
            "a client pipeline")
# A request about saved Spaces. The second group also starts ordinary descriptions ("list of books", "status board"),
# so it counts only alone or when it points at existing Spaces.
SAVED = re.compile(r"(?:show|view|edit|update|rename|redesign|add|remove|delete|archive|restore|duplicate|undo|pin|unpin"
                   r"|hide|confirm|cancel|enable|disable|grant|revoke)\b"
                   r"|(?:list|open|change|export|preview|status|owner)(?:$|\s+(?:my|all|spaces?|the|spc_\w*|-).*)",
                   re.IGNORECASE | re.DOTALL)

_OPEN = f"sign in to your Hermes dashboard first, then open {PAGE} in that same browser"
_HELP = ("Describe a Space and I'll draft its layout here. For example:\n"
         + "".join(f"- {example}\n" for example in EXAMPLES)
         + f"\nDrafts are not saved. To create, see or change your Spaces, {_OPEN}. "
           "Spaces must first be turned on from the computer that runs Ruby.")
_SAVED = (f"This chat can't read or change saved Spaces, because it can't confirm who is asking. To do that, {_OPEN}. "
          "Here I can only draft a new one: describe what you want to keep track of.")
_UNCLEAR = ("I couldn't turn that into a Space. Name what you want to track and the details to keep, for example "
            f"\"{EXAMPLES[0]}\". Leave out passwords and keys. You can also {_OPEN}.")
_LONG = f"That description is too long to draft here. Keep it under {MAX_TEXT} characters."
_UNAVAILABLE = "Drafting a Space isn't available in this Ruby install right now."


def _count(items: list, noun: str) -> str:
    kinds = ", ".join(dict.fromkeys(item["type"] for item in items))
    return f"{len(items)} {noun}{'' if len(items) == 1 else 's'} ({kinds})"


def _block(definition: dict) -> str:
    """JSON that decodes to the same definition, but whose text cannot close the code block, render as markup or act
    as a Hermes reply directive (``MEDIA:<path>``, ``[[...]]``, which the host also honours inside code blocks)."""
    body = re.sub(r"[`<>&]", lambda m: f"\\u{ord(m[0]):04x}", json.dumps(definition, indent=1))
    body = body.replace("[[", "\\u005b\\u005b")
    return "```json\n" + re.sub(r"(?i)(media):", r"\1\\u003a", body) + "\n```"


def draft(text: str) -> str:
    """The whole reply to one Spaces chat message. Reads and writes nothing, and never raises."""
    text = text.strip() if isinstance(text, str) else ""
    if text.lower() in ("", "?", "help"):
        return _HELP
    if SAVED.match(text):
        return _SAVED
    if len(text) > MAX_TEXT:
        return _LONG
    try:
        definition = importlib.import_module(".builder", __package__).build(text)
        shape = f"{_count(definition['fields'], 'field')} and {_count(definition['widgets'], 'widget')}"
        block = _block(definition)
    except ValueError:
        return _UNCLEAR
    except Exception:  # noqa: BLE001 -- a chat reply must not carry an internal error
        return _UNAVAILABLE
    return (f"Here is a draft Space with {shape}. Nothing has been saved.\n\n{block}\n\n"
            f"To create it, {_OPEN}. Describe it the same way there, check the review, then confirm.")
