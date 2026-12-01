"""Leave-one-out test: predict each ranked day from the other days.

Only days ranked with price included are predicted, because that is the
decision the picker makes. Taste-only days still serve as examples.
"""

from dataclasses import dataclass
from itertools import combinations

from obedar.config import Llm
from obedar.taste import ORDER_BASIS, Dish, Ranking, best_first, score_dishes


@dataclass(frozen=True)
class DayResult:
    actual: Ranking
    predicted: list[Dish]

    @property
    def top_hit(self) -> bool:
        return self.predicted[0] == self.actual.dishes[0]

    @property
    def pairs(self) -> int:
        return len(list(combinations(self.actual.dishes, 2)))

    @property
    def correct_pairs(self) -> int:
        return sum(
            self.predicted.index(better) < self.predicted.index(worse)
            for better, worse in combinations(self.actual.dishes, 2)
        )


def leave_one_out(llm: Llm, guide: str, rankings: list[Ranking]) -> list[DayResult]:
    results = []
    for held_out in rankings:
        if held_out.basis != ORDER_BASIS:
            continue
        others = [ranking for ranking in rankings if ranking is not held_out]
        scores = score_dishes(llm, guide, others, list(held_out.dishes))
        results.append(DayResult(held_out, best_first(scores)))
    return results
