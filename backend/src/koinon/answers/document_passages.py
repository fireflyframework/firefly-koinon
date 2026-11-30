# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Generation-local handles for verbatim passages from verified document reads."""

import re

from koinon.answers.dtos import EvidenceAnswerPlan, QuoteSelection
from koinon.answers.rendering import AnswerSelectionError


class DocumentPassages:
    def __init__(self, question: str):
        self.question = question.strip()
        self.verified_abstention = False
        self._choices: dict[str, QuoteSelection] = {}

    def candidates(self, facts):
        for fact in facts:
            if fact.kind != "quote":
                continue
            # Short dotted words, initials, quotations and paragraph breaks can carry
            # context across a boundary. Never force a model to select a broken fact.
            boundaries = list(re.finditer(r"[.!?][\"'”’]*\s+|\n{2,}", fact.text))
            ambiguous = False
            spans = []
            offset = 0
            for boundary in boundaries:
                punctuation = boundary.group().rstrip()
                before = fact.text[:boundary.start()]
                word = re.search(r"[^\W\d_]+$", before)
                if punctuation == "." and word and word.group().casefold() in {"prof", "profa", "srta"}:
                    continue
                abbreviated = punctuation == "." and word is not None and len(word.group()) <= 3
                ambiguous |= abbreviated or len(punctuation) > 1 or "\n\n" in boundary.group()
                if abbreviated:
                    continue
                end = boundary.start() + len(punctuation)
                if fact.text[offset:end].strip():
                    spans.append(fact.text[offset:end].strip())
                offset = boundary.end()
            if fact.text[offset:].strip():
                spans.append(fact.text[offset:].strip())
            if ambiguous and fact.text.strip():
                yield fact, QuoteSelection(fact_id=fact.id, quote=fact.text)
            for passage in spans:
                if not ambiguous or passage != fact.text:
                    yield fact, QuoteSelection(fact_id=fact.id, quote=passage)

    def next_id(self, choice):
        # Copying similar ordinal IDs can select a different sentence from the same page.
        # Include a bounded lexical hint; the registry remains the sole authority for the handle.
        words = re.findall(r"[^\W_]+", choice.quote.casefold())
        hint = "_".join(dict.fromkeys([*words[:2], *words[-2:]]))[:36]
        return f"p{len(self._choices) + 1}_{hint}"

    def present(self, choice):
        key = self.next_id(choice)
        self._choices[key] = choice
        return key

    def active(self, facts):
        pool = {fact.id: fact for fact in facts}
        return [
            {"id": key, "source": pool[choice.fact_id].label, "text": choice.quote}
            for key, choice in self._choices.items()
            if choice.fact_id in pool
        ]

    def project(self, view, current, pool, fits):
        previous = self.active(pool)
        view["document_passages"] = []
        for fact, choice in self.candidates(current):
            candidate = {"id": self.next_id(choice), "source": fact.label, "text": choice.quote}
            if not fits(view, "document_passages", candidate):
                continue
            self.present(choice)
            view["document_passages"].append(candidate)
        for candidate in previous:
            if not fits(view, "document_passages", candidate):
                break
            view["document_passages"].append(candidate)

    def resolve(self, plan):
        try:
            quotes = [self._choices[key] for key in dict.fromkeys(plan.passages)]
        except KeyError as error:
            raise AnswerSelectionError("UNKNOWN_DOCUMENT_PASSAGE", repairable=True) from error
        return EvidenceAnswerPlan.model_validate(
            {**plan.model_dump(exclude={"passages"}), "quotes": [*plan.quotes, *quotes]}
        )
