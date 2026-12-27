"""Turn shop search evidence into short replies for customers."""

import argparse
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from document_search import SHOP_DOCUMENT, Evidence, ShopSearch, normalize


@dataclass(frozen=True)
class Reply:
    status: str
    text: str
    source: str
    evidence: tuple[Evidence, ...] = ()


def hours_answer(row: Evidence, words: set[str]) -> str:
    days, morning, evening = row.text.split(" | ", 2)
    morning = morning.removeprefix("Morning: ")
    evening = evening.removeprefix("Evening: ")
    label = f"On a regular {days}" if days == "Sunday" else days
    asks_opening = bool(words & {"open", "opens", "opening"})
    asks_closing = bool(words & {"close", "closes", "closing", "shut"})
    both_sessions = {"morning", "evening"} <= words
    if "hours" in words or both_sessions or (asks_opening and asks_closing):
        return f"{label}, we are open {morning} and {evening}."
    if asks_closing:
        session = morning if "morning" in words else evening
        closing_time = session.rsplit(" to ", 1)[-1]
        return f"{label}, we close at {closing_time}."
    if asks_opening:
        session = evening if "evening" in words else morning
        opening_time = session.split(" to ", 1)[0]
        return f"{label}, we open at {opening_time}."
    return f"{label}, we are open {morning} and {evening}."


def delivery_answer(rows: tuple[Evidence, ...]) -> str:
    sentences = []
    for row in rows:
        text = row.text.removeprefix("- ").rstrip(".")
        if text.startswith("Available "):
            sentences.append(f"We deliver {text.removeprefix('Available ')}.")
        elif ": " in text:
            label, value = text.split(": ", 1)
            sentences.append(f"The {label.lower()} is {value}.")
    return " ".join(sentences)


def customer_reply(question: str, search: ShopSearch) -> Reply:
    """Return a customer-facing reply and the document lines that support it."""
    result = search.search(question)
    query = normalize(question)
    words = set(query.split())
    contact = tuple(
        row for row in search.sections.get("Staff contact", ())
        if row.text.startswith("- Phone: ")
    )
    call = "Please check with shop staff."
    if contact:
        phone = contact[0].text.removeprefix("- Phone: ").rstrip(".")
        call = f"Please call the shop at {phone}."

    if result.status == "clarify":
        choices = " or ".join(result.choices)
        return Reply("clarify", f"Which rice brand did you mean, {choices}?", result.source)

    catalog = tuple(row for row in result.matches if row.section == "Current rice catalog")
    hours = tuple(row for row in result.matches if row.section == "Opening hours")
    delivery = tuple(row for row in result.matches if row.section == "Home delivery")
    answers = []
    sources = []

    asks_price = bool(words & {"price", "cost", "prices", "pricing"}) or "how much" in query
    asks_weight = bool(words & {"kg", "kilo", "kilos", "kilogram", "kilograms", "weigh", "weight"})
    asks_delivery_price = bool(delivery) and "bag" not in words
    if len(catalog) == 1 and asks_price and not (asks_weight or asks_delivery_price):
        brand, price, *_ = catalog[0].text.split(" | ")
        answers.append(f"{brand} rice is {price.removeprefix('Bag price: ')}.")
        sources.extend(catalog)
    elif len(catalog) > 1:
        brands = ", ".join(row.text.split(" | ", 1)[0] for row in catalog)
        answers.append(f"The catalog lists {brands}. Which brand would you like to ask about?")
        sources.extend(catalog)

    if hours:
        if words & {"now", "today", "tomorrow", "currently"}:
            answers.append(f"Staff can confirm the hours for a specific date. {call}")
            sources.extend(contact)
        answers.extend(hours_answer(row, words) for row in hours)
        sources.extend(hours)

    if delivery:
        details = delivery_answer(delivery)
        if details:
            answers.append(details)
            sources.extend(delivery)
        if re.search(r"\b(?:deliver to|delivery to|deliver at|my (?:area|address))\b", query):
            answers.append(f"Staff can confirm whether we deliver to your address. {call}")
            sources.extend(contact)

    asks_stock = bool(words & {"stock", "stocked"}) or bool(
        re.search(r"\b(?:is .+ available|do you (?:still )?have)\b", query)
    )
    if asks_stock and not delivery and len(catalog) <= 1:
        stock_reply = f"Staff can confirm today's stock. {call}"
        if not answers:
            return Reply("refer_to_staff", stock_reply, result.source, contact)
        answers.append(stock_reply)
        sources.extend(contact)

    if not answers:
        if contact and words & {"contact", "phone", "staff"}:
            return Reply("answered", call, result.source, contact)
        message = "I couldn't find that detail in the shop information."
        if asks_price and not catalog and not delivery and not asks_weight:
            message = "I couldn't find a matching rice price in the catalog."
        return Reply("refer_to_staff", f"{message} {call}", result.source, contact)

    return Reply("answered", " ".join(answers), result.source, tuple(dict.fromkeys(sources)))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question", help="Customer question to answer")
    parser.add_argument("--document", type=Path, default=SHOP_DOCUMENT)
    parser.add_argument("--json", action="store_true", help="Include evidence and source locations")
    args = parser.parse_args()

    try:
        reply = customer_reply(args.question, ShopSearch(args.document))
    except (OSError, ValueError) as error:
        parser.exit(2, f"Could not load the shop document: {error}\n")
    print(json.dumps(asdict(reply), indent=2) if args.json else reply.text)


if __name__ == "__main__":
    main()
