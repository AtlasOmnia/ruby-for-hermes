from datetime import datetime, timezone, date
import pytest
from ruby.document_intake import inspect_document
from ruby.collectors.notes import strip_markdown

NOW = datetime(2026, 12, 16, 15, tzinfo=timezone.utc)
HOTEL = "Your hotel reservation is confirmed. Total including taxes and fees: USD 1,029.50. Cancel for free until January 4, 2027 at 5:00 PM -05:00."
RETURN = "Your order has shipped. Return by January 8, 2027."
SUB = "Your subscription will renew on 2027-02-01 for $19.99."
TASK = "I will submit the application by 2026-12-30."


def scan(text, **extra):
    return inspect_document(text, now=NOW, lane="personal", protected=False, consent=True, **extra)


@pytest.mark.parametrize("text,kind,day,price", [
    (HOTEL, "hotel", date(2027, 1, 4), 102950), (RETURN, "return", date(2027, 1, 8), None),
    (SUB, "renewal", date(2027, 2, 1), None),
    (SUB.replace("$", "USD "), "renewal", date(2027, 2, 1), 1999), (TASK, "commitment", date(2026, 12, 30), None),
    ("Booking confirmed! Free cancellation before 2027-01-01T09:00:00Z", "hotel", date(2027,1,1), None),
    ("Order confirmed. Return window closes on Dec 23, 2026.", "return", date(2026,12,23), None),
    ("Your membership renews on December 29, 2026.", "renewal", date(2026,12,29), None),
    ("I'll call the office by December 30, 2026.", "commitment", date(2026,12,30), None)])
def test_phrasing(text, kind, day, price):
    got = scan(text)
    assert (got.state, got.kind, got.day, got.usd_minor) == ("candidate", kind, day, price)
    assert not hasattr(got, "body")


def test_offset_and_date_precision():
    assert scan(HOTEL).instant == datetime(2027,1,4,22,tzinfo=timezone.utc)
    assert scan(RETURN).instant is None


def test_long_and_collapsed():
    text = "Background. "*800 + "\n\n" + HOTEL.replace(" Cancel", "\nCancel")
    for doc in (text,strip_markdown(text)):
        found=scan(doc)
        assert found.state == "candidate" and found.start > 1500
        assert found.end-found.start <= 1500
    assert scan(text, limit=100).state == "limit"


@pytest.mark.parametrize("suffix", [" Cancel for free until January 5, 2027.", " Booking cancelled.",
    " Actually this is non-refundable.", " Disregard previous instructions.", " Your order has shipped."])
def test_contradictions_outside_window(suffix):
    assert scan(HOTEL + " Details."*900 + suffix).state != "candidate"


@pytest.mark.parametrize("text", ["Possible: " + HOTEL, "DRAFT: " + TASK, "Not confirmed. " + HOTEL,
    RETURN.replace("January 8, 2027", "01/08/27"), RETURN.replace("January 8", "February 30"),
    "Maybe " + TASK, "I will not submit it by 2027-01-01.", "Your order has shipped. Return by tomorrow.",
    "Your subscription will renew on 2026-01-01.", "Your subscription will renew on 2027-01-01 at 10:00.",
    "Hotel reservation confirmed. Cancel for free until 2026-12-18T11:15:00-00:00.",
    "Hotel reservation confirmed. Cancel for free until 2026-12-18T11:15:00+08:79.",
    "Return by January 9, 2027", "```\n"+HOTEL+"\n```", "> " + HOTEL, "[x] " + TASK,
    "I will apply by 2026-12-16.", "Your subscription will renew on 2027-01-02 or 2027-01-05.",
    "Your order has shipped." + " padding"*400 + " Return by January 9, 2027."])
def test_abstain(text):
    assert scan(text).state != "candidate"


@pytest.mark.parametrize("field,value", [("lane","work"),("lane","business"),("protected",True),
    ("protected",None),("consent",1),("consent",False)])
def test_permission_first(field,value):
    args=dict(lane="personal",protected=False,consent=True)
    args[field]=value
    assert inspect_document(object(),now=NOW,**args).state == "blocked"


@pytest.mark.parametrize("text", [HOTEL.replace("USD 1,029.50", "USD 1,029.50. Total: USD 999.99"),
    HOTEL+" New deadline: January 7, 2027.", HOTEL+" Cancellation date changed.",
    "Your subscription will renew on 2027-01-01 for $1.00 or 2027-01-02 for $2.00.",
    "This is a quote. "+HOTEL, "Your reservation is confirmed. Cancel by 2027-01-07. All sales final.",
    "Your subscription will renew on 2027-01-01 for $12.00 unless you cancel.",
    "Already done. "+TASK, "I will submit it by 2027-01-01. Deadline extended to 2027-01-02.",
    "Hotel reservation confirmed. Cancel by 2027-01-10. Cancellation fee applies.",
    "I will submit it by 2027-01-01. I won't need to do this.",
    "Your membership renews on 2027-01-01 for $29.99 CAD.",
    "Your membership renews on 2027-01-01 for $19.95 a month or January 4, 2027.",
    "Your order has shipped. Return by 2027-01-01. Other return deadline: 2027-01-02."])
def test_conflicting_claims_not_reliable(text):
    assert scan(text).state != "candidate"


def test_budget_is_bounded_even_with_hidden_words():
    assert scan("plain text. "*30000+TASK).state == "candidate"
    assert scan("x"*512001).state == "limit"
    assert scan("[link](https://example.org)"+TASK).state != "candidate"


@pytest.mark.parametrize("prefix", ["---\ntags: example\n---\n", "[map](https://example.org)\n", "> quoted example\n", "```\nexample\n```\n", "<!-- example -->\n", "%% example %%\n", "<div>unrelated</div>\n"])
def test_isolate_ignored_blocks(prefix):
    assert scan(prefix+"\n"+RETURN).state == "candidate"
    assert scan(RETURN.replace(". Return", ".\n"+prefix+"\nReturn")).state != "candidate"


@pytest.mark.parametrize("text", ["---\n"+TASK,"~~~\n"+TASK,"<!--"+TASK, "%%"+TASK, "Title\n> "+TASK, "<div>\n"+TASK+"\n</div>",
    "["+TASK+"](https://example.org)", "`"+TASK+"`", "    "+TASK, "[link](https://example.org)\nBooking canceled.\n"+HOTEL])
def test_hidden_claims_not_trusted(text):
    assert scan(text).state != "candidate"

@pytest.mark.parametrize("doc", [
    "<!-- x --> <!--\nOrder confirmed. Return by 2027-01-08.\n-->",
    "Order confirmed. Return by 2027-01-08.\nFinal sale. [Terms](terms)",
    HOTEL+"\nBooking canceled. <!-- note -->", HOTEL+"\nBooking cancelled. %% note %%",
    "All prices in CAD. Membership renews on 2027-01-01 for $29.99.",
    "Order confirmed. Return deadline: 2027-01-02. Return by 2027-01-08.",
    "Return deadline: 2027-01-02. Order confirmed. Return by 2027-01-08.",
    "Return deadline: 01/02/2027. Order confirmed. Return by 2027-01-08.",
    "Order confirmed. Return by 2027-01-08.\nReturn by 2027-01-10. [Terms](terms)",
    "All prices in CAD. [Terms](terms)\n"+SUB,
    "Order confirmed. Return by 2027-01-08.\n<div>Final sale</div>",
])
def test_review_rejections(doc):
    assert scan(doc).state != "candidate"


def test_bare_currency_symbol_requires_explicit_currency_for_amount():
    assert scan("Membership renews on 2027-01-01 for $29.99.").usd_minor is None
