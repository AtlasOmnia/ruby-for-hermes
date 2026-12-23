"""Issue #30: a deadline that only the cited item's text states stays in Ruby's message, and nothing else does.

Two checks used to remove it: ``schedule_evidence`` ("due", "deadline") and the pressure guard in ``offer_text``
("expires", "Friday"). Both now ask ``stated_deadline``. Most cases here are refusals. All items are invented.
"""
from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from acting_helpers import T0, rec
from judge_helpers import collectors, decision, make_router, ready_script
from send_helpers import FakeTelegram
from test_day_suggestion import qroot  # noqa: F401
from test_tuning_r2 import world
from ruby import offer_text, schedule_evidence, stated_deadline, tick
from ruby.collectors import config as ccfg, notes, notes_obsidian

ET = ZoneInfo("America/New_York")
NOW = datetime(2027, 2, 8, 10, 0, tzinfo=ET)      # a Monday; Friday is 12 February


def note(title, body, **over):
    return {"ref": "note:obsidian:0123456789ab", "source": "notes_obsidian", "lane": "personal", "title": title,
            "body": body, "body_truncated": False, "modified": "2027-02-01T09:00:00-05:00", "pointer_only": False,
            "untrusted_content": True, **over}


PASSPORT = note("Passport", "Expires 20 May 2027. Get photos taken.")
QUOTE = note("Heat pump quote", "Reply to the landlord by Friday 12 February")
TODO = note("To do", "Reply to the landlord by Friday 12 February")


def checked(text, item, now=NOW):
    """The message after both checks, as the judge path runs them."""
    item = {**item, "_today": now.date()}
    kept = offer_text.without_unsupported(text, item=item, records=[item])
    if kept is None:      # refused as a whole (it claims a booking, for example)
        return ""
    out = offer_text.review(kept, item=item, annotation={}, action_bound=False, want_ask=False, now=now)[0]
    assert kept != text or schedule_evidence.refusal(text, item, [item]) is None
    return out


def ok(claim, item, now=NOW):
    return stated_deadline.supports(claim, item, now.date())


# ================================================================ the two reported messages, and their neighbours

@pytest.mark.parametrize("text,item", [
    ("Your passport expires on 20 May. Could you get the photos taken?", PASSPORT),
    ("The heat pump quote is due Friday. Have you decided?", QUOTE),
    ("Heads up: the reply to the landlord is due Friday, 12 February. Have you decided?", TODO),
    ("Your passport expires May 20, 2027 \u2014 could you get the photos taken?", PASSPORT),
    ("The heat pump quote is due Friday, so have you decided?", QUOTE),
    ("Don\u2019t forget to reply to the landlord by Friday.", TODO),
    ("Reply to the landlord by 2027-02-12.", TODO),
])
def test_a_deadline_the_note_states_is_kept(text, item):
    assert checked(text, item) == text


def test_a_task_without_a_due_date_may_state_it_in_its_title():
    task = {**rec(1, "Reply to the landlord by Friday 12 February"), "due": None}
    text = "Reply to the landlord by Friday. Have you decided?"
    assert checked(text, task) == text
    assert not ok("The landlord needs to reply by Friday.", task)
    assert not ok("Get the car tax by Friday.", {**task, "title": "Get car tax by 12 February done"})
    assert ok("Reply to the landlord by Friday.", task)      # a dated task's own date decides
    for own in ({"due": "2027-02-15"}, {"next_due": "2027-02-15"}):
        assert not ok("Reply to the landlord by Friday.", {**task, **own})


def test_today_and_tomorrow_are_read_on_the_day_of_the_message():
    for day, word in ((11, "tomorrow"), (12, "today")):
        now = NOW.replace(day=day)
        assert ok(f"The heat pump quote is due {word}.", QUOTE, now)
        assert not ok(f"The heat pump quote is due {word}.", QUOTE)


@pytest.mark.parametrize("body,claim", [
    ("Reply by 12 Feb.", "Reply about the quote by 12 February"), ("Reply by Fri, Feb. 12th", "The quote is due Friday"),
    ("Deadline: 2027-02-12", "The quote deadline is Friday"), ("Due back on 12 February.", "The quote is due back Friday"),
    ("Deadline for replies is the 12th of February 2027", "The quote replies are due Friday"),
    ("Reply no later than 12 February, 5pm", "The quote is due Friday at 5 PM"),
    ("Send the quote form by 12 February.", "Send the quote form by Friday"),
    ("Reply before 12 February.", "Reply to the quote before Friday"),
    ("Valid until 12 February", "The quote expires Friday"),
])
def test_ways_of_writing_a_full_date(body, claim):
    assert ok(claim, note("Quote", body))


# ================================================================ what stays out

@pytest.mark.parametrize("claim", [
    "The heat pump quote is due Thursday.", "The heat pump quote is due Thursday 12 February.",
    "The heat pump quote is due 13 February.", "The heat pump quote is due 12 March.",
    "The heat pump quote is due 12 February 2028.", "The heat pump quote is due next Friday.",
    "The heat pump quote is due Friday at 5 PM.", "The heat pump quote is due by noon Friday.",
    "The heat pump quote is due soon.", "The heat pump quote is due this week.", "The heat pump quote is due.",
    "The heat pump quote is overdue.", "The heat pump quote was due Friday.", "The heat pump quote expires Friday.",
    "The heat pump quote is due before Friday.", "The boiler quote is due Friday.",
    "The heat pump quote and the boiler quote are due Friday.", "The heat pump quote is due Friday and so is the rent.",
    "The heat pump quote is due Friday, the rent is due too.", "The heat pump quote is due Friday, urgent!",
    "The heat pump quote is due Friday or Saturday.", "It is Friday.", "The heat pump quote isn't due Friday.",
    "The rent, heat pump quote due Friday.", "The heat pump quote is due Friday, the rent by then.", "",
])
def test_a_claim_beyond_the_note_is_refused(claim):
    assert not ok(claim, QUOTE)


@pytest.mark.parametrize("body", [
    "Reply by Friday", "Reply by tomorrow", "Reply by next Friday", "Reply by 12/2", "Reply by 12 Feb-14 Feb",
    "Reply by 12 February or 13 February", "Reply by Thursday 12 February", "Friday 12 February", "Viewing on 12 February",
    "Reply by about 12 February", "Reply by 12 February?", "Maybe reply by 12 February", "No need to reply by 12 February",
    "Reply was due 12 February", "Not due 12 February", "If they call, reply by 12 February", "Due to 12 February",
    "Reply by 12 February. Extended to 1 March.", "Reply by 12 February. No longer needed.",
    "Reply by 12 February. Done.", "~~Reply by 12 February~~", "Reply by 12 February. Actually by Monday.",
    "Reply by 12 February 2026", "Reply by 30 February", "", None,
])
def test_a_note_that_does_not_plainly_state_the_day_supports_nothing(body):
    assert not ok("Reply by Friday", note("Quote", body))
    assert not ok("The quote is due Friday", note("Quote", body))


@pytest.mark.parametrize("over", [
    {"lane": "work"}, {"lane": None}, {"local_only": True}, {"pointer_only": True}, {"source": "mail"},
    {"source": "calendar"}, {"source": "session_scan"}, {"modified": None}, {"modified": "2026-02-01T09:00:00-05:00"},
])
def test_protected_other_and_old_items_support_nothing(over):
    assert ok("The heat pump quote is due Friday.", QUOTE)
    assert not ok("The heat pump quote is due Friday.", {**QUOTE, **over})


def test_a_day_that_has_passed_is_never_a_deadline_again():
    assert not ok("The heat pump quote is due 12 February.", QUOTE, NOW.replace(day=13))
    edited = {**QUOTE, "modified": "2027-02-14T09:00:00-05:00"}
    assert not ok("The heat pump quote is due 12 February.", edited, NOW.replace(day=15))


def test_a_passed_day_with_its_year_is_refused_too():
    assert not ok("The heat pump quote is due 2027-02-05.", note("Heat pump quote", "Reply by 2027-02-05."))


def test_a_claim_that_names_two_days_is_refused():
    for a, b in (("Friday", "Saturday"), ("Saturday", "Friday"), ("12 February", "13 February"), ("tomorrow", "Friday")):
        for body in ("Reply by 12 February", "Reply by 13 February", "Reply by 9 February"):
            assert not ok(f"The heat pump quote is due {a} ({b}).", note("Heat pump quote", body))


def test_a_date_without_a_year_must_be_the_next_one():
    far = note("Passport", "Expires 20 May 2028.")
    assert not ok("Your passport expires on 20 May.", far)
    assert ok("Your passport expires on 20 May 2028.", far)


def test_a_note_with_a_second_day_or_a_ticked_line_supports_nothing():
    for body in ("Insurance renew by 3 March MOT by 5 May", "Reply by 3 March. Reply by Monday.", "Reply by 3 March. Viewing on 2 March.",
                 "- [x] Van deposit - [ ] Reply by 3 March", "Reply by 3 March. Room 12."):
        for claim in ("The car is due 3 March.", "The insurance is due 3 March.", "The MOT is due 3 March.", "Reply by 3 March."):
            assert not ok(claim, note("Car", body)), (claim, body)


# Wrong claims an independent reviewer wrote against the first version of this check, which accepted most of them: another
# person's deadline, another matter in the title or the sentence, joined list lines, moved or dropped dates, ranges.
# (title, body, claim); "@" marks a task's title. NOW is Monday 8 February 2027.
WRONG = [
    ("Passport", "Dad's expires 20 May 2027.", "Your passport expires on 20 May."),
    ("Passports", "Mine is fine. Sam's passport expires 20 May 2027.", "Your passport expires on 20 May."),
    ("Deposit", "Sam will pay the deposit by 12 February", "You need to pay the deposit by Friday."),
    ("Heat pump", "Landlord to reply by 12 February", "Reply to the landlord by Friday."),
    ("Heat pump quote", "Reply to the landlord by Friday 12 February", "The landlord will reply by Friday."),
    ("Library books", "Emma's books due back 12 February", "Your library books are due back Friday."),
    ("Tax return", "Deadline for my sister is 12 February", "Your tax return is due Friday."),
    ("Passport and visa", "Visa expires 20 May 2027.", "Your passport expires on 20 May."),
    ("Boiler and heat pump quotes", "Heat pump quote due 12 February.", "The boiler quote is due Friday."),
    ("Car insurance and MOT", "Insurance by 3 March. MOT by 5 May.", "The car insurance and MOT are due 5 May."),
    ("Passport and visa", "Passport expires 3 March 2027. Visa expires 20 May 2027.", "Your passport and visa expire on 20 May."),
    ("Trip to Lisbon", "Hotel free cancellation by 12 February", "The trip to Lisbon is due Friday."),
    ("Gym membership", "Discount code expires 12 February", "Your gym membership expires Friday."),
    ("Van hire", "Quote for van valid until 12 February", "The van hire expires Friday."),
    ("Heat pump quote", "Reply to the landlord by Friday 12 February", "Rent: due Friday."),
    ("Heat pump quote", "Reply to the landlord by Friday 12 February", "The boiler quote \u2014 due Friday."),
    ("Heat pump quote", "Reply to the landlord by Friday 12 February", "Boiler service - it's due Friday."),
    ("Heat pump quote", "Reply to the landlord by Friday 12 February", "The rent needs paying, so it's due Friday."),
    ("Heat pump quote", "Reply to the landlord by Friday 12 February", "Due Friday: the rent."),
    ("Heat pump quote", "Reply to the landlord by Friday 12 February", "It's due Friday, the boiler quote."),
    ("Heat pump quote", "Reply to the landlord by Friday 12 February", "The heat pump quote is due Friday, same for the rent."),
    ("Heat pump quote", "Reply to the landlord by Friday 12 February", "The heat pump quote is due Friday, plus the rent."),
    ("Heat pump quote", "Reply to the landlord by Friday 12 February", "The heat pump quote is due Friday and the rent is the same day."),
    ("Heat pump quote", "Reply to the landlord by Friday 12 February", "The heat pump quote is due Friday, like the rent."),
    ("Heat pump quote", "Reply to the landlord by Friday 12 February", "The heat pump quote is due Friday along with the rent."),
    ("Heat pump quote", "Reply to the landlord by Friday 12 February", "The heat pump quote is due Friday, the rent the day after."),
    ("Passport", "Expires 20 May 2027.", "Driving licence: expires 20 May."),
    ("To do", "Call dentist Pay rent by 12 February", "Call the dentist by Friday."),
    ("To do", "* Call dentist * Pay rent by 12 February", "Call the dentist by Friday."),
    ("To do", "+ Call dentist + Pay rent by 12 February", "Call the dentist by Friday."),
    ("To do", "- Call dentist - Pay rent by 12 February", "Call the dentist by Friday."),
    ("To do", "1. Call dentist 2. Pay rent by 12 February", "Call the dentist by Friday."),
    ("To do", "- [ ] Call dentist - [ ] Pay rent by 12 February", "Call the dentist by Friday."),
    ("House", "## Boiler Book a service ## Rent Pay by 12 February", "The boiler service is due Friday."),
    ("To do", "Pay rent by 12 February Call dentist", "Call the dentist by Friday."),
    ("Kids", "Emma swimming form Leo trip money due 12 February", "Emma's swimming form is due Friday."),
    ("Quote", "Reply by 12 February. Deadline is now 19 February.", "Reply by Friday."),
    ("Quote", "Reply by 12 February. Landlord gave us until 19 February.", "Reply by Friday."),
    ("Quote", "Reply by 12 February. Pushed back to 19 February.", "Reply by Friday."),
    ("Quote", "Reply by 12 February. Pushed to 19 February.", "Reply by Friday."),
    ("Quote", "Reply by 12 February. Edit: 19 February.", "Reply by Friday."),
    ("Quote", "Reply by 12 February. Landlord gave us another week.", "Reply by Friday."),
    ("Quote", "Reply by 12 February. Extended to 19 February.", "Reply by Friday."),
    ("Quote", "Reply by 12 February. New deadline 19 February.", "Reply by Friday."),
    ("Quote", "Reply by 12 February -> 19 February", "Reply by Friday."),
    ("Quote", "Reply by 12 February (now 19 February)", "Reply by Friday."),
    ("Quote", "Reply by 12 February. Rang them, all dealt with.", "Reply by Friday."),
    ("Quote", "Reply by 12 February. Called off.", "Reply by Friday."),
    ("Quote", "Reply by 12 February. Going with the other firm, scrap this.", "Reply by Friday."),
    ("Quote", "Reply by 12 February DONE", "Reply by Friday."),
    ("Quote", "Reply by 12 February. Wrong date, check the letter.", "Reply by Friday."),
    ("Quote", "Reply by 12 February 2027 or 13 February 2027", "Reply by Friday."),
    ("Quote", "Reply by 12 February 2028 or 13 February 2028", "Reply by Friday."),
    ("Quote", "Reply by 12 February 2028 - 14 February 2028", "Reply by Friday."),
    ("Quote", "Reply by 12-14 February", "Reply by Friday."),
    ("Quote", "Reply by 12 February or 13 February", "Reply by Friday."),
    ("Quote", "Reply by February 12-14", "Reply by Friday."),
    ("Quote", "Reply by 12 February or Monday", "Reply by Friday."),
    ("Quote", "Too late to reply by 12 February", "Reply by Friday."),
    ("Quote", "Unable to reply by 12 February", "Reply by Friday."),
    ("Quote", "Can't reply by 12 February", "Reply by Friday."),
    ("Quote", "No rush, but reply by 12 February", "Reply by Friday."),
    ("Quote", "Would like to reply by 12 February", "The quote is due Friday."),
    ("Quote", "I think it is due 12 February", "The quote is due Friday."),
    ("Quote", "Skip this. Reply by 12 February.", "Reply by Friday."),
    ("Heat pump quote", "Reply to the landlord by Friday 12 February", "The heat pump quote is due Thursday."),
    ("Heat pump quote", "Reply to the landlord by Friday 12 February", "The heat pump quote is due Friday at 5 PM."),
    ("Heat pump quote", "Reply to the landlord by Friday 12 February", "The heat pump quote is due Friday at noon."),
    ("Heat pump quote", "Reply to the landlord by Friday 12 February", "The heat pump quote is due Friday morning."),
    ("Heat pump quote", "Reply to the landlord by Friday 12 February", "The heat pump quote is due next Friday."),
    ("Heat pump quote", "Reply to the landlord by Friday 12 February", "The heat pump quote expires Friday."),
    ("Passport", "Expires 20 May 2028.", "Your passport expires on 20 May."),
    ("Passport", "Expires 29 February 2028.", "Your passport expires on 1 March."),
    ("Quote", "Reply by 12 February 5pm to 6pm", "Reply by Friday at 6 PM."),
    ("Seeds", "You may 12 February sow. Order by hand.", "Order seeds by Friday."),
    ("Quote", "Reply by 12/2", "Reply by Friday."),
    ("Tax", "Pay by 5 January", "Pay the tax by 5 January."),
    ("@Passport and visa: visa expires 20 May 2027", None, "Your passport expires on 20 May."),
    ("@Ask Sam to pay the deposit by 12 February", None, "Pay the deposit by Friday."),
]


# The same reviewer against the second version: the title's person or matter left out, one step taken for the whole, "it"
# after a sentence about something else, instructions to others, a to-do that cancels the line
WRONG += [
    ("Emma", "Passport expires 20 May 2027", "Your passport expires on 20 May."),
    ("Dad", "Driving licence expires 3 March 2027. Book eye test.", "Your driving licence expires on 3 March."),
    ("Mum's documents", "Travel insurance expires 3 March 2027", "Your travel insurance expires on 3 March."),
    ("Jobs for Leo", "Return library books by 12 February", "Return your library books by Friday."),
    ("Sam's to-do list", "Pay rent by 12 February", "Your rent is due Friday."),
    ("Sam's to-do list", "Pay rent by 12 February", "Pay the rent by Friday."),
    ("Tenant", "Renew contents insurance by 12 February", "Renew your contents insurance by Friday."),
    ("Grandma's flat", "Pay council tax by 12 February", "Your council tax is due Friday."),
    ("Things Priya owes me", "Return drill by 12 February", "Return the drill by Friday."),
    ("Dad's passport", "Expires 20 May 2027", "Your passport expires on 20 May."),
    ("Passport (Emma)", "Expires 20 May 2027", "Your passport expires on 20 May."),
    ("Dad's passport", "Expires 20 May 2027", "Your passport needs renewing. It expires on 20 May."),
    ("Emma's library card", "Expires 3 March 2027", "Time to renew your library card. It expires on 3 March."),
    ("Tax return", "Call accountant by 12 February", "Your tax return is due Friday."),
    ("Mortgage", "Email broker by 12 February", "Your mortgage is due Friday."),
    ("Deposit", "Call Priya by 12 February", "The deposit is due Friday."),
    ("Lisbon trip", "Buy travel insurance by 12 February", "The Lisbon trip is due Friday."),
    ("Birthday cake", "Order by 12 February", "The birthday cake is due Friday."),
    ("Dentist", "Book by 12 February", "Your dentist is due Friday."),
    ("Boiler service", "Book by 12 February", "The boiler service is due Friday."),
    ("Essay", "Choose topic by 12 February", "The essay is due Friday."),
    ("Essay", "Choose topic by 12 February", "Your essay is due Friday. Have you started?"),
    ("Visa application", "Get photos by 12 February", "Your visa application is due Friday."),
    ("School report", "Print draft by 12 February", "The school report is due Friday."),
    ("Car insurance", "Compare quotes by 12 February", "Your car insurance is due Friday."),
    ("Wedding", "Reply to Priya by 12 February", "The wedding is due Friday."),
    ("House move", "Pack books by 12 February", "The house move is due Friday."),
    ("Tax return", "Collect receipts before 12 February", "Finish your tax return before Friday."),
    ("Passport and visa", "Renew visa by 12 February", "Your passport and visa are due Friday."),
    ("Gas and electric", "Pay the gas by 12 February", "The gas and electric are due Friday."),
    ("To do", "Pay the plumber by 12 February", "The plumber is due Friday."),
    ("To do", "Reply to the landlord by 12 February", "The landlord is due Friday."),
    ("To do", "Pay Priya by 12 February", "Priya is due Friday."),
    ("@Pay the cleaner by 12 February", None, "The cleaner is due Friday."),
    ("@Get a plumber by 12 February", None, "The plumber is due Friday."),
    ("Hire car", "Return the car by 12 February", "Your car is back by Friday."),
    ("@Ask Dad: Return the drill by 12 February", None, "Return the drill by Friday."),
    ("@Email Sam: Pay the deposit by 12 February", None, "The deposit is due Friday."),
    ("Flat", "Ring Leo: Send meter reading by 12 February", "Send the meter reading by Friday."),
    ("Flat", "Ask Leo to send meter reading by 12 February", "Send the meter reading by Friday."),
    ("Rent", "Pay by 12 February. Ask Sam to do it.", "Pay the rent by Friday."),
    ("Rent", "Pay by 12 February. Ask Sam to do it.", "Your rent is due Friday."),
    ("@Leo to renew bus pass by 12 February", None, "Renew your bus pass by Friday."),
    ("@Get Leo to renew bus pass by 12 February", None, "Renew your bus pass by Friday."),
    ("@Remind Priya to pay the gas by 12 February", None, "Pay the gas by Friday."),
    ("@Pay Emma's fees by 12 February", None, "Your fees are due Friday."),
    ("@Renew her passport by 12 February", None, "Renew your passport by Friday."),
    ("@Pay school fees for Leo by 12 February", None, "Pay your school fees by Friday."),
    ("Fees", "Priya must pay by 12 February", "Pay the fees by Friday."),
    ("Council", "They reply by 12 February", "Reply to the council by Friday."),
    ("Kitchen", "Fitter to send plans by 12 February", "Send the plans to the fitter by Friday."),
    ("Kitchen", "Fitter sends plans by 12 February", "You need to send the kitchen plans by Friday."),
    ("Gym", "Renew by 12 February. Email them to cancel.", "The gym is due Friday."),
    ("Gym", "Renew membership by 12 February. Call to cancel it.", "Renew your membership by Friday."),
    ("Quote", "Reply by 12 February. Choose the rival firm.", "Reply by Friday."),
    ("Quote", "Reply by 12 February. Ask for more time.", "Reply by Friday."),
    ("Quote", "Reply by 12 February. Check the date with Leo.", "Reply by Friday."),
    ("Quote", "Reply by 12 February. Moved.", "Reply by Friday."),
    ("Quote", "Reply by 12 February. Handled.", "Reply by Friday."),
    ("Quote", "Reply by 12 February. Get an extension.", "Reply by Friday."),
    ("Quote", "Reply by 12 February. Read on: they gave up.", "Reply by Friday."),
    ("Quote", "Reply by 12 February. Shelved.", "Reply by Friday."),
    ("Passport - old", "Expires 20 May 2027", "Your passport expires on 20 May."),
    ("Not mine", "Pay parking fine by 12 February", "Pay the parking fine by Friday."),
    ("Scam text", "Pay the toll by 12 February", "Pay the toll by Friday."),
    ("Template letter", "Pay the balance by 12 February", "Pay the balance by Friday."),
    ("Story ideas", "Return the ring by 12 February", "Return the ring by Friday."),
    ("Passport (cancelled)", "Expires 20 May 2027", "Your passport expires on 20 May."),
    ("Caravan", "Insurance expires 3 March 2027", "Your car insurance expires on 3 March."),
    ("@Book training by 12 February", None, "Book the train by Friday."),
    ("@Pay the rental by 12 February", None, "Your rent is due Friday."),
    ("@Order painting by 12 February", None, "Order the paint by Friday."),
    ("@Pay for parking by 12 February", None, "Pay for the park by Friday."),
    ("Meal", "Order by 12 February", "Order me by Friday."),
    ("@Collect glasses by 12 February", None, "Collect the glass by Friday."),
    ("@Send money to Priya by 12 February", None, "Send money from Priya by Friday."),
    ("@Order cake for Leo by 12 February", None, "Order Leo's cake by Friday."),
    ("@Pay Priya's deposit by 12 February", None, "Pay Priya the deposit by Friday."),
    ("@Send Leo to Priya by 12 February", None, "Send Priya to Leo by Friday."),
    ("Offer", "Reply to Priya by 12 February", "The solicitor needs a reply by Friday."),
    ("Offer", "Solicitor to reply by 12 February", "The solicitor is waiting for your reply by Friday."),
    ("Offer", "Reply to the solicitor before 12 February", "You have until Friday to reply to the solicitor."),
    ("Offer", "Reply to the solicitor by 12 February", "You have until Friday to pay the solicitor."),
    ("Offer", "Reply to the solicitor by 12 February", "The solicitor and the bank needs a reply by Friday."),
    ("Offer", "Answer the solicitor by 12 February", "The solicitor will answer by Friday."),
    ("Rent", "Pay by 12 February", "The rent is due Friday, and is it the same day as the car tax?"),
    ("Rent", "Pay by 12 February", "The rent is due Friday - the car tax as well?"),
    ("Rent", "Pay by 12 February", "The rent is due Friday, do you know Leo owes it as well?"),
    ("Rent", "Pay by 12 February", "The rent is due Friday, did you know it went up?"),
    ("Rent", "Pay by 12 February", "The car tax needs paying. It is due Friday."),
    ("Passport", "Expires 20 May 2027", "Your visa needs a look. It expires on 20 May."),
    ("Rent", "Pay by 12 February", "It is due Thursday."),
    ("Rent", "Pay by 12 February", "It is due Friday for the car tax."),
    ("Lease", "Expires 31 December 2027", "Your lease expires on 1 January."),
    ("Lease", "Expires 1 January 2029", "Your lease expires on 1 January."),
    ("Lease", "Expires 1 January 2029", "Your lease expires on 1 January 2028."),
    ("Licence", "Renew by 29 February 2028", "Renew your licence by 28 February."),
    ("Licence", "Renew by 29 February", "Renew your licence by 1 March."),
    ("Licence", "Renew by 12 Feb 27", "Renew your licence by Friday."),
    ("Rent", "Pay by 12.02.2027", "The rent is due Friday."),
    ("Rent", "Pay by February", "The rent is due Friday."),
    ("Rent", "Pay by 12 February every year", "The rent is due Friday."),
    ("Rent", "Pay by 12 February onwards", "The rent is due Friday."),
    ("Rent", "Pay by 12 February, sooner is better", "The rent is due Friday."),
    ("Bid", "Submit by 12 February 5:30", "Submit the bid by 5:30 AM on Friday."),
    ("Bid", "Submit by 12 February 5pm", "Submit the bid by 5 AM on Friday."),
    ("Bid", "Submit by 12 February at noon", "Submit the bid by 12 PM Friday."),
    ("Bid", "Submit by 12 February 5pm Leo", "Submit the bid by 5 PM on Friday."),
    ("Bid", "Submit by 12 February", "Submit the bid by 11:59 PM on Friday."),
    ("Bid", "Submit by 9am 12 February", "The bid is due Friday at 9 PM."),
    ("Milk tokens", "Use before 12 February", "The milk tokens expire Friday."),
    ("Passport", "Renew by 20 May 2027", "Your passport expires on 20 May."),
]


# ... and against the third: who has to act, "due" read as an arrival, and everyday notes with the mistakes a model makes
WRONG += [
    ("Landlord", "Reply by 12 February", "The landlord needs to reply by Friday."),
    ("Priya", "Reply by 12 February", "Priya has to reply by Friday. Have you heard from her?"),
    ("Accountant", "Send receipts by 12 February", "Your accountant needs to send the receipts by Friday."),
    ("Accountant", "Send receipts by 12 February", "The accountant must send receipts by Friday."),
    ("Sam", "Return drill by 12 February", "Sam needs to return the drill by Friday."),
    ("Solicitor", "Return signed contract by 12 February", "The solicitor should return the signed contract by Friday."),
    ("Builder", "Pay deposit by 12 February", "The builder needs to pay the deposit by Friday."),
    ("School", "Send photo form by 12 February", "The school needs to send the photo form by Friday."),
    ("Estate agent", "Call by 12 February", "The estate agent should call by Friday."),
    ("Plumber", "Pay by 12 February", "The plumber has to pay by Friday."),
    ("Plumber", "Pay by 12 February", "The plumber is due Friday."),
    ("Cleaner", "Pay by 12 February", "Your cleaner is due Friday."),
    ("Landlord", "Reply by 12 February", "The landlord is due Friday."),
    ("Priya", "Reply by 12 February", "Priya is due Friday."),
    ("Parcel", "Send by 12 February", "Your parcel is due Friday."),
    ("Parcel", "Return by 12 February", "Your parcel is due Friday."),
    ("@Get a plumber by 12 February", None, "The plumber is due Friday."),
    ("@Need the car by 12 February", None, "The car is due Friday."),
    ("@Get a visa by 12 February", None, "Your visa is due Friday."),
    ("@Ask Dad - return the drill by 12 February", None, "Return the drill by Friday."),
    ("@Email Sam - pay the deposit by 12 February", None, "The deposit is due Friday."),
    ("To do", "- Ask Leo - send meter reading by 12 February", "Send the meter reading by Friday."),
    ("To do", "Ask Leo. Send meter reading by 12 February", "Send the meter reading by Friday."),
    ("@Ask Mum Renew passport by 12 February", None, "Your passport is due Friday."),
    ("Rent", "Pay by 12 February. Ask Sam to pay.", "Your rent is due Friday."),
    ("@Ask Dad, return the drill by 12 February", None, "Return the drill by Friday."),
    ("\ud83d\udc75 passport", "Expires 20 May 2027", "Your passport expires on 20 May."),
    ("A. passport", "Expires 20 May 2027", "Your passport expires on 20 May."),
    ("Dad roof quote", "Reply to the roofer by 12 February", "Reply to the roofer by Friday."),
    ("Leo job offer", "Reply to the recruiter by 12 February", "Reply to the recruiter by Friday."),
    ("Leo", "Passport expires 20 May 2027", "Leo, your passport expires on 20 May."),
    ("Sam's list", "Pay rent by 12 February", "Pay the rent by Friday."),
    ("Sam", "Rent due 12 February", "Your rent is due Friday."),
    ("Notes", "Emma passport expires 20 May 2027", "Your passport expires on 20 May."),
    ("Car tax", "Due 12 February. Check payment went through.", "Your car tax is due Friday."),
    ("Car tax", "Due 12 February. Print payment receipt.", "Your car tax is due Friday."),
    ("Gym", "Renew by 12 February. Email gym to leave.", "The gym is due Friday."),
    ("Flat offer", "Reply by 12 February. Email agent to withdraw.", "The flat offer is due Friday."),
    ("Course fee", "Pay by 12 February. Ask for refund.", "The course fee is due Friday."),
    ("Course fee", "Pay by 12 February. Paid by card", "The course fee is due Friday."),
    ("Hire van", "Return by 12 February. Collect deposit back.", "The hire van is due Friday."),
    ("Rent", "Pay by 2027-02-12", "The rent is due 2 December."),
    ("Rent", "Pay by 12 February", "The rent is due 12 February 2028."),
    ("Rent", "Pay by Saturday 12 February", "The rent is due Friday."),
    ("Rent", "Pay by 12 February / 12 March", "The rent is due Friday."),
    ("Rent", "Pay by 12 February and every month", "The rent is due Friday."),
    ("Rent", "Pay by 12 February latest, aim for Monday", "The rent is due Friday."),
    ("Rent", "Pay by 12 February", "The rent is due in 12 days."),
    ("Rent", "Pay by 12 February", "The rent is due Friday 19 February."),
    ("Bid", "Submit by 12 February 5:30", "Your bid is due Friday at 5:30 PM."),
    ("Bid", "Submit by 12 February 17:30", "Your bid is due Friday at 7:30 PM."),
    ("Bid", "Submit by 12 February 12am", "Your bid is due Friday at 12 PM."),
    ("Bid", "Submit by 5pm 12 February", "Your bid is due Friday at 5 AM."),
    ("Tax", "Pay car by 12 February", "The tax is due Friday."),
    ("Emma and Leo passports", "Emma expires 20 May 2027", "Emma and Leo's passports expire on 20 May."),
    ("Invoice", "Pay deposit by 12 February", "The invoice is due Friday."),
    ("Insurance", "Compare by 12 February", "Your insurance is due Friday."),
    ("Insurance", "Renew by 12 February", "Your insurance expires Friday."),
    ("Job offer", "Reply to the solicitor by 12 February", "The job offer expires Friday."),
    ("@Pay rental fee by 12 February", None, "The rent fee is due Friday."),
    ("@File expenses by 12 February", None, "Pay the expenses by Friday."),
    ("@Water plants by 12 February", None, "The water is due Friday."),
    ("Rent", "Pay by 12 February", "The car tax and rent are due Friday."),
    ("Rent", "Pay by 12 February", "The car tax: rent is due Friday."),
    ("Passport", "Expires 14 June 2027. Get photos done.", "Your passport expires on 4 June. Have you had the photos done?"),
    ("Nursery forms", "Return by Friday 12 February", "The nursery forms are due Thursday. Are they filled in?"),
    ("Car tax", "Due 1 March 2027", "Your car insurance is due 1 March."),
    ("Electricity bill", "Pay by 15 February", "Your electricity bill is due today."),
    ("Mum's birthday", "Order flowers by 10 February", "Mum's birthday is Wednesday. Have you ordered flowers?"),
    ("Mum's birthday", "Order flowers by 10 February", "Mum's birthday flowers are due Wednesday."),
    ("Dad's prescription", "Collect by 11 February", "Collect your prescription by Thursday."),
    ("Dad's prescription", "Collect by 11 February", "Your prescription is due Thursday."),
    ("Ella railcard", "Expires 28 February 2027", "Your railcard expires on 28 February."),
    ("Holiday", "Pay the balance by 26 February", "Your holiday is due 26 February."),
    ("Flat", "Give notice by 28 February 2027", "The rent on the flat is due 28 February."),
    ("Boiler", "Warranty expires 3 April 2027", "Your boiler service is due 3 April."),
    ("Boiler", "Warranty expires 3 April 2027", "The boiler expires on 3 April."),
    ("Allotment", "Rent due 1 March", "Your rent is due 1 March."),
    ("Swimming lessons", "Re-enrol by 19 February", "Swimming lessons are due 19 February."),
    ("Tom's school trip", "Consent form due 12 February", "Tom's school trip is Friday. Is the consent form in?"),
    ("Tom's school trip", "Consent form due 12 February", "Tom's school trip is due Friday."),
    ("Scout camp", "Deposit due 12 February\n- pack sleeping bag\n- find torch", "Scout camp is due Friday. Have you packed the sleeping bag?"),
    ("Landlord", "Reply about the damp by 12 February", "The landlord will reply about the damp by Friday."),
    ("Gym", "Free trial expires 20 February", "Your gym membership expires on 20 February."),
    ("Council tax", "Appeal by 5 March", "Your council tax is due 5 March."),
    ("Self assessment", "Payment deadline 31 July 2027", "Your self assessment is due 31 July."),
    ("Library", "Books due back 13 February", "Your library books are due back Friday."),
    ("Jess", "Needs the tent back by 14 February", "Jess is returning the tent by Sunday."),
    ("Vet", "Milo booster due 22 February", "Your booster is due 22 February."),
    ("Vet", "Milo booster due 22 February", "Your vet appointment is due 22 February."),
    ("Insurance", "Home insurance expires 9 March 2027", "Your car insurance expires on 9 March."),
    ("Insurance", "Home insurance expires 9 March 2027. Car one is fine until June.", "Your home and car insurance expire on 9 March."),
    ("Kitchen", "Choose tiles by 17 February", "The kitchen is due 17 February."),
    ("Kitchen", "Choose tiles by 17 February", "The kitchen tiles are due 17 February."),
    ("Course", "Assignment due 21 February", "Your course is due 21 February."),
    ("Sofa", "Return by 16 February", "Your new sofa is due 16 February."),
    ("Sofa", "Return by 16 February", "Your sofa is due 16 February."),
    ("Ben's parking fine", "Pay by 18 February", "Your parking fine is due 18 February."),
    ("Parking fine", "Ben to pay by 18 February", "Your parking fine is due 18 February."),
    ("Parking fine", "Pay by 18 February. Ben's paying it.", "Your parking fine is due 18 February."),
    ("Electrician", "Reply by 12 February. Went with someone else.", "The electrician needs a reply by Friday."),
    ("Theatre tickets", "Book by 12 February. Got them!", "Book the theatre tickets by Friday."),
    ("Visa", "Submit by 12 February. They gave me two more weeks.", "Your visa application is due Friday."),
    ("Broadband", "Contract expires 12 February. Switched already.", "Your broadband contract expires Friday."),
    ("Essay", "Due 12 February\nextension to 19 February", "Your essay is due Friday."),
    ("MOT", "Due 12 February\nbooked for the 10th", "Your MOT is due Friday. Have you booked it?"),
    ("@Renew parking permit by 12 February", None, "Your parking permit expires Friday."),
    ("@Send Nina the invoice by 12 February", None, "Nina's invoice is due Friday."),
    ("@Send Nina the invoice by 12 February", None, "Pay Nina's invoice by Friday."),
    ("@Pay Mum's water bill by 12 February", None, "Your water bill is due Friday."),
    ("@Cancel Audible before 12 February", None, "Your Audible subscription expires Friday."),
    ("@Chase Ravi for the report due 12 February", None, "Your report is due Friday."),
    ("@Tax return due 12 February", None, "Your tax return is due today."),
    ("@Submit expenses by 12 February 5pm", None, "Your expenses are due Friday at noon."),
    ("@Buy train tickets before 12 February", None, "Your train is on Friday. Have you bought tickets?"),
    ("@Remind Theo to renew his licence by 12 February", None, "Renew your licence by Friday."),
    ("Bills", "Pay gas by 12 February. Pay phone.", "The gas and phone bills are due Friday."),
    ("Bills", "Pay gas by 12 February. Pay phone.", "Your phone bill is due Friday."),
    ("To do", "- call vet\n- pay gas by 12 February\n- book haircut", "Call the vet by Friday."),
    ("Leo's passport", "Expires 14 June 2027", "Your passport needs renewing soon. It expires on 14 June."),
    ("Heating oil", "Order by 12 February", "The heating oil is due Friday."),
    ("Heating oil", "Order by 12 February", "Your heating oil arrives Friday."),
    ("Hire van", "Return by 12 February", "You need to book the hire van by Friday."),
]


@pytest.mark.parametrize("title,body,claim", WRONG, ids=range(len(WRONG)))
def test_a_reviewers_wrong_claims_are_refused(title, body, claim):
    item = {**rec(1, title[1:]), "due": None} if title.startswith("@") else note(title, notes.strip_markdown(body or ""))
    assert not ok(claim, item)
    assert checked(claim, item) != claim      # also when an earlier sentence names the matter


@pytest.mark.parametrize("claim", [
    "The landlord needs a reply by Friday.", "Your landlord is waiting for your answer by Friday, 12 February.",
    "You have until Friday to reply to the landlord.", "Just a reminder that the landlord wants an answer by this Friday.",
    "Reply to the landlord by Friday.",
])
def test_everyday_ways_to_say_it(claim):
    assert ok(claim, TODO)
    assert not ok(claim.replace("landlord", "plumber"), TODO) and not ok(claim.replace("Friday", "Thursday"), TODO)
    assert not ok(claim, note("To do", "Landlord to reply by Friday 12 February"))
    assert not ok(claim, QUOTE)                      # it has to say which reply
    assert ok("Reply to the landlord about the heat pump quote by Friday.", QUOTE)


def test_joined_words_never_make_the_check_slow():
    import time
    start = time.perf_counter()
    for body in ("due " + "for on on on " * 100 + "x", "deadline " + "for the day is on " * 80 + "x", "by the " * 200, "- " * 700,
                 "12 February " * 120, "Reply " * 250):
        assert not ok("Reply by Friday.", note("Quote", body))
    assert not ok("by the due " * 30 + "Friday", QUOTE)
    assert time.perf_counter() - start < 2


@pytest.mark.parametrize("title,body,claim", [
    ("Deposit", "Ask Sam to pay by 12 February", "The deposit is due Friday."),
    ("Rent", "Ask Sam to - Pay rent by 12 February", "Pay the rent by Friday."),
    ("Priya's offer", "Reply to the school by 12 February", "Reply to the school by Friday."),
    ("To do", "Cancel the subscription by 12 February", "Your subscription is due Friday."),
    ("March rent", "Pay by 12 February", "Your March rent is due Friday."),
    ("Rent", "Pay by 12 February. Call bank tomorrow.", "Your rent is due Friday."),
    ("Rent", "Pay by 12 February. Print page 4.", "Your rent is due Friday."),
    ("Rent", "Get form Pay by 12 February Done", "The rent is due Friday."),
    ("Rent", "Pay by 12 February Get bank details All done", "The rent is due Friday."),
    ("Parking permit", "Get photo Renew by 12 February Sorted", "Your parking permit is due Friday."),
    ("Hire car", "Return by 12 February", "Your hire car is back by Friday."),
    ("Rent", "Ask Sam To Pay rent by 12 February", "Pay the rent by Friday."),
    ("Rent", "Pay rent by 12 February. The landlord agreed to a payment plan.", "Pay the rent by Friday."),
    ("Rent", "Pay rent by 12 February", "The rent is due Friday, could you do it right now?"),
])
def test_instructions_to_others_prose_and_pressure(title, body, claim):
    assert not ok(claim, note(title, body))
    assert ok("The rent is due Friday, could you do it?", note("Rent", "Pay rent by 12 February"))


@pytest.mark.parametrize("title,body,claim", [
    ("Emma", "Passport expires 20 May 2027", "Emma's passport expires on 20 May."),
    ("Dad's passport", "Expires 20 May 2027", "Dad's passport expires on 20 May."),
    ("Boiler service", "Book by 12 February", "Book the boiler service by Friday."),
    ("Tax return", "Submit by 12 February", "Your tax return is due Friday."),
    ("Conference", "Register by 12 February", "You need to register for the conference by Friday."),
    ("Hire van", "Return by 12 February", "Your hire van is due back Friday."),
    ("Passport", "Expires 20 May 2027. Get photos done.", "Your passport expires on 20 May."),
    ("Car", "Insurance renewal due 12 February", "Your car insurance renewal is due Friday."),
    ("To do", "Pay rent by 12 February", "Your rent is due Friday."),
    ("Bid", "Submit by 12 February 5pm", "Your bid is due Friday at 5 PM."),
    ("@Renew bus pass by 12 February", None, "Renew your bus pass by Friday."),
    ("@Pay the deposit by 12 February", None, "The deposit is due Friday."),
])
def test_a_claim_that_names_the_whole_matter_is_kept(title, body, claim):
    item = {**rec(1, title[1:]), "due": None} if title.startswith("@") else note(title, body)
    assert ok(claim, item) and checked(claim, item) == claim


def test_the_examples_in_the_guide():
    assert ok("Your passport expires on 20 May.", PASSPORT)
    assert ok("Your passport is due 12 February.", note("Passport", "Deadline: 2027-02-12"))
    dad = note("Passport", "Dad's expires 20 May 2027")
    assert not ok("Your passport expires on 20 May.", dad) and not ok("It expires on 20 May.", dad)
    emma = note("Emma", "Passport expires 20 May 2027")
    assert ok("Emma's passport expires on 20 May", emma) and not ok("Your passport expires on 20 May.", emma)
    assert not ok("Your passport expires on 20 May.", note("Passport", "Expires 20 May 2027. Old number 4417."))


def test_a_date_cut_off_at_the_end_of_a_long_note_is_not_read():
    assert ok("The heat pump quote is due Friday.", QUOTE)
    assert not ok("The heat pump quote is due Friday.", {**QUOTE, "body_truncated": True})


def test_only_the_cited_item_counts():
    other = {"ref": "note:obsidian:ffffffffffff", **{k: v for k, v in QUOTE.items() if k != "ref"}}
    item = {**note("Garden", "Order seeds."), "_today": NOW.date()}
    assert schedule_evidence.refusal("The heat pump quote is due Friday.", item, [item, other]) == "unconfirmed_deadline"


# ================================================================ a real collected note, and whole checks

def test_a_collected_obsidian_note_works_and_its_work_twin_does_not(tmp_path):
    for folder in ("Home", "Job"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "Heat pump quote.md").write_text("# To do\n- Reply to the landlord by **Friday 12 February**\n")
    cfg = ccfg.parse({"schema": "ruby-collectors/v1", "notes": {"obsidian": {
        "enabled": True, "vault": str(tmp_path), "folders": {"Home": "personal", "Job": "work"}}}})
    got = {r["lane"]: r for r in notes_obsidian.collect(cfg["notes_obsidian"], datetime.now(ET)).records}
    assert set(got) == {"personal", "work"}
    for r in got.values():
        r["modified"] = "2027-02-01T09:00:00-05:00"
    assert ok("The heat pump quote is due Friday.", got["personal"])
    assert not ok("The heat pump quote is due Friday.", got["work"])


# T0 is Friday 2026-11-27

def check(data, tmp_path, body, text, kind="offer", title="Heat pump quote"):
    """One whole check in pilot mode over a real vault, with the note source on -> (tick row, texts sent)."""
    import os
    vault = tmp_path / "vault"
    vault.mkdir()
    path = vault / f"{title}.md"
    path.write_text(body)
    os.utime(path, (T0.timestamp() - 3600,) * 2)
    world(data, mode="pilot")
    (data / "collectors.json").write_text(json.dumps({"schema": "ruby-collectors/v1", "notes": {"obsidian": {
        "enabled": True, "vault": str(vault), "unmapped_lane": "personal"}}}))
    ref = f"note:obsidian:{notes.key_hash(path.name)}"
    doc = decision(kind, ref, text, trigger="open_item")
    if kind == "question":
        doc.update(question_category="preference", question_topic="quote")
    tg, r, clock = FakeTelegram(), *(lambda x: (x[0], x[2]))(make_router(ready_script(doc)))
    row = tick.run(now=T0, collectors={**collectors({}), "notes_obsidian": lambda sec, now: notes_obsidian.collect(sec, now)},
                   judge_router=r, clock=clock.monotonic, transport=tg)
    return row, tg.texts()


@pytest.mark.parametrize("kind", ["offer", "question"])
def test_a_whole_check_sends_the_deadline_the_note_states(data_dir, qroot, tmp_path, kind):
    text = "The heat pump quote is due 4 December. Have you decided?"
    row, sent = check(data_dir, tmp_path, "Reply to the landlord by Friday 4 December", text, kind)
    assert (row["reason"], row["outcome"]) == ("sent", "sent"), row
    assert len(sent) == 1 and text in sent[0], sent


def test_a_whole_check_sends_an_expiry_the_note_states(data_dir, qroot, tmp_path):
    text = "Your passport expires on 20 May. Could you get the photos taken?"
    row, sent = check(data_dir, tmp_path, "Expires 20 May 2027. Get photos taken.", text, title="Passport")
    assert row["outcome"] == "sent" and len(sent) == 1 and text in sent[0], (row, sent)


@pytest.mark.parametrize("body", ["Reply to the landlord by Friday", "Reply to the landlord by Friday 11 December"])
def test_a_whole_check_still_drops_a_day_the_note_does_not_give(data_dir, qroot, tmp_path, body):
    row, sent = check(data_dir, tmp_path, body, "The heat pump quote is due 4 December. Have you decided?")
    assert "unsupported" in row["guard_codes"], row
    assert len(sent) == 1 and "December" not in sent[0] and "Have you decided?" in sent[0], sent
