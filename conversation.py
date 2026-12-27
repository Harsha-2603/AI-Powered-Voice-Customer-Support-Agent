"""Remember the rice brand and price intent between questions."""

import re
from dataclasses import dataclass

from document_search import ShopSearch, normalize
from voice_assistant import VoiceTurn


PRICE_QUESTION = re.compile(r"\b(?:how much|price|prices|cost|pricing)\b")


@dataclass
class ConversationContext:
    brand: str = ""
    price_followup: bool = False

    def rewrite(self, text: str, search: ShopSearch) -> str:
        words = normalize(text)
        mentioned = search.matching_brands(words)
        if self.price_followup and len(mentioned) == 1 and (
            words.startswith(("what about ", "how about "))
            or words in search.aliases
        ):
            return f"How much is a bag of {mentioned[0]} rice?"
        if self.brand and not mentioned and (
            PRICE_QUESTION.search(words) or "stock" in words or "available" in words
        ):
            return re.sub(r"\b(?:it|that rice|that brand)\b", self.brand, text, flags=re.I)
        return text

    def remember(self, turn: VoiceTurn, search: ShopSearch) -> None:
        if turn.status not in {"answered", "clarify", "refer_to_staff"}:
            return
        question = normalize(self.rewrite(turn.transcript, search))
        brands = search.matching_brands(question)
        if PRICE_QUESTION.search(question):
            self.price_followup = turn.status in {"answered", "clarify"}
            self.brand = brands[0] if turn.status == "answered" and len(brands) == 1 else ""
        elif len(brands) == 1:
            self.brand = brands[0] if turn.brand_confident else ""
