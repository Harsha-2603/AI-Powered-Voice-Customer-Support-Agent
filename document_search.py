"""Search the shop's Markdown document and return evidence with source locations."""

import argparse
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path


SHOP_DOCUMENT = Path(__file__).with_name("Shop-Information.md")


@dataclass(frozen=True)
class Evidence:
    section: str
    line: int
    text: str


@dataclass(frozen=True)
class SearchResult:
    status: str
    source: str
    matches: tuple[Evidence, ...] = ()
    choices: tuple[str, ...] = ()


def normalize(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


class ShopSearch:
    def __init__(self, document: Path = SHOP_DOCUMENT):
        self.source = document.name
        self.sections: dict[str, list[Evidence]] = {}
        self.catalog: dict[str, Evidence] = {}
        self.aliases: dict[str, set[str]] = {}
        self.hours: dict[str, Evidence] = {}
        section = ""

        for number, line in enumerate(document.read_text(encoding="utf-8-sig").splitlines(), 1):
            if line.startswith("## "):
                section = line[3:].strip()
                self.sections[section] = []
            elif section and line.strip():
                self.sections[section].append(Evidence(section, number, line.strip()))

        for row in self.sections.get("Current rice catalog", []):
            cells = self.table_cells(row.text)
            if len(cells) != 4 or not cells[-1].replace(",", "").isdecimal():
                continue
            brand, rate, kg, bag_price = cells
            price = f"{int(bag_price.replace(',', '')):,}"
            self.catalog[brand] = Evidence(
                row.section, row.line,
                f"{brand} | Bag price: ₹{price} per bag | Rate: {rate} | Kg: {kg}",
            )
            for name in brand.split("/"):
                names = {normalize(name), normalize(name.replace(".", ""))}
                for alias in names:
                    if alias:
                        self.aliases.setdefault(alias, set()).add(brand)

        for row in self.sections.get("Opening hours", []):
            cells = self.table_cells(row.text)
            if len(cells) == 3 and re.search(r"\d+:\d{2}", cells[-1]):
                days, morning, evening = cells
                self.hours[normalize(days)] = Evidence(
                    row.section, row.line, f"{days} | Morning: {morning} | Evening: {evening}"
                )

        if not self.catalog or not self.hours:
            raise ValueError("The document needs a rice catalog and an opening-hours table.")

    @staticmethod
    def table_cells(line: str) -> list[str]:
        if not (line.startswith("|") and line.endswith("|")):
            return []
        return [cell.strip() for cell in line[1:-1].split("|")]

    def matching_brands(self, question: str) -> list[str]:
        hits = []
        for alias, brands in self.aliases.items():
            for match in re.finditer(rf"\b{re.escape(alias)}\b", question):
                hits.append((match.start(), match.end(), brands))

        # A longer brand name at the same location takes precedence over a substring.
        found = set()
        for start, end, brands in hits:
            if any(
                other_start <= start and end <= other_end
                and (other_start, other_end) != (start, end)
                for other_start, other_end, _ in hits
            ):
                continue
            found.update(brands)
        return sorted(found, key=str.casefold)

    def matching_hours(self, question: str) -> list[Evidence]:
        words = set(question.split())
        sunday = "sunday" in words
        weekday = bool(words & {
            "monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
            "weekday", "weekdays",
        })
        holiday = bool(words & {"holiday", "holidays"})

        return [
            row for days, row in self.hours.items()
            if ("holiday" in days) == holiday
            and (sunday == weekday or ("sunday" in days) == sunday)
        ]

    def search(self, question: str) -> SearchResult:
        query = normalize(question)
        words = set(query.split())
        brands = self.matching_brands(query)
        if len(brands) > 1:
            return SearchResult("clarify", self.source, choices=tuple(brands))

        matches = [self.catalog[brand] for brand in brands]
        if words & {
            "hours", "open", "opens", "opening", "close", "closes", "closing",
            "holiday", "holidays", "shut",
        }:
            matches.extend(self.matching_hours(query))
        if words & {"deliver", "delivers", "delivery", "delivered", "shipping"}:
            matches.extend(self.sections.get("Home delivery", []))
        if words & {"contact", "phone", "staff", "stock"}:
            matches.extend(self.sections.get("Staff contact", []))
        if not brands and re.search(
            r"\b(?:what|which) (?:types|varieties|grades|brands|rice do you (?:have|sell))\b",
            query,
        ):
            matches.extend(self.catalog.values())
        status = "found" if matches else "no_match"
        return SearchResult(status, self.source, tuple(matches))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question", help="Customer question to search for")
    parser.add_argument("--document", type=Path, default=SHOP_DOCUMENT)
    parser.add_argument("--json", action="store_true", help="Return structured search evidence")
    args = parser.parse_args()

    try:
        result = ShopSearch(args.document).search(args.question)
    except (OSError, ValueError) as error:
        parser.exit(2, f"Could not load the shop document: {error}\n")

    if args.json:
        print(json.dumps(asdict(result), indent=2))
    elif result.status == "clarify":
        print(f"Which rice brand did you mean? {', '.join(result.choices)}")
    elif result.status == "no_match":
        print(f"No matching evidence found in {result.source}.")
    else:
        for match in result.matches:
            print(f"{match.text} [{result.source}:{match.line}, {match.section}]")


if __name__ == "__main__":
    main()
