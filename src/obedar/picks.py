"""Finds upcoming days without an order, and remembers what was offered on them."""

import json
from dataclasses import asdict, dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from obedar.api import AVAILABLE, CanteenApi
from obedar.config import WEEKDAYS, Config
from obedar.ordering import OrderRequest
from obedar.storage import write_private
from obedar.taste import (
    Dish,
    best_first,
    clean_name,
    is_banned,
    load_examples,
    score_dishes,
)

# Discord shows at most this many choices in one menu.
MAX_OPTIONS = 25


@dataclass(frozen=True)
class Option:
    meal_id: int
    product_id: int
    name: str
    price: float

    @property
    def dish(self) -> Dish:
        return Dish(self.name, self.price)


@dataclass(frozen=True)
class Pick:
    """One day's offer, best option first, and the order placed for it, if any."""

    day: str
    canteen: str
    canteen_id: int
    options: tuple[Option, ...]
    ordered_product_id: int | None = None
    order_id: int | None = None
    announced: bool = False

    @property
    def suggested_product_id(self) -> int:
        """The ordered dish when it is one of the options, otherwise the best option."""
        offered = {option.product_id for option in self.options}
        if self.ordered_product_id is not None and self.ordered_product_id in offered:
            return self.ordered_product_id
        return self.options[0].product_id

    def option(self, product_id: int) -> Option:
        return next(o for o in self.options if o.product_id == product_id)

    def request(self, product_id: int) -> OrderRequest:
        option = self.option(product_id)
        return OrderRequest(
            self.canteen_id, date.fromisoformat(self.day), option.meal_id, option.product_id
        )

    def with_order(self, product_id: int, order_id: int) -> "Pick":
        return replace(self, ordered_product_id=product_id, order_id=order_id)

    def without_order(self) -> "Pick":
        return replace(self, ordered_product_id=None, order_id=None)


def load_picks(path: Path) -> dict[str, Pick]:
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {
        day: Pick(**(pick | {"options": tuple(Option(**option) for option in pick["options"])}))
        for day, pick in raw.items()
    }


def save_pick(path: Path, pick: Pick) -> None:
    picks = load_picks(path) | {pick.day: pick}
    content = {day: asdict(saved) for day, saved in picks.items()}
    write_private(path, json.dumps(content, ensure_ascii=False, indent=2))


def reconcile(pick: Pick, orders: list[dict[str, Any]]) -> Pick:
    """Make a pick show what the site says is ordered that day."""
    that_day = [order for order in orders if order["date"].startswith(pick.day)]
    if not that_day:
        return pick.without_order()
    order = next((o for o in that_day if o["id"] == pick.order_id), that_day[0])
    return pick.with_order(order["productId"], order["id"])


def new_days(config: Config, today: date, known: set[str]) -> list[tuple[str, date]]:
    """Canteen and date of each upcoming configured day that was not offered yet."""
    end = today + timedelta(days=config.ordering.horizon_days)
    return [
        (canteen, day) for canteen, day in _wanted_days(config, today, end) if str(day) not in known
    ]


def build_pick(
    config: Config, api: CanteenApi, names: dict[int, str], canteen: str, day: date
) -> Pick | None:
    """Rank one day's menu; None when it is not published yet."""
    canteen_id = api.canteen_id(canteen)
    options = available_options(config, api, canteen_id, day, names)
    if not options:
        return None
    pick = Pick(str(day), canteen, canteen_id, rank_options(config, options))
    # A day you already ordered yourself comes with that order.
    return reconcile(pick, api.orders())


def _wanted_days(config: Config, today: date, end: date) -> list[tuple[str, date]]:
    canteens = {day.weekday: day.canteen for day in config.days}
    upcoming = (today + timedelta(days=n) for n in range(1, (end - today).days + 1))
    return [
        (canteens[WEEKDAYS[day.weekday()]], day)
        for day in upcoming
        if WEEKDAYS[day.weekday()] in canteens
    ]


def available_options(
    config: Config, api: CanteenApi, canteen_id: int, day: date, names: dict[int, str]
) -> list[Option]:
    options = []
    for item in api.menu(canteen_id)["menu"]:
        product = item.get("product")
        if item["date"] != str(day) or item["status"] != AVAILABLE or not product:
            continue
        name = clean_name(names.get(product["id"]) or product["name"])
        affordable = item["price"] <= config.ordering.max_price
        if affordable and not is_banned(name, config.taste):
            options.append(Option(item["mealId"], product["id"], name, item["price"]))
    return options[:MAX_OPTIONS]


def rank_options(config: Config, options: list[Option]) -> tuple[Option, ...]:
    guide = config.taste.preferences_file.read_text(encoding="utf-8")
    # The same name and price twice is the same choice; keep the first.
    dishes = {option.dish: option for option in reversed(options)}
    scores = score_dishes(config.llm, guide, load_examples(config.taste), list(dishes))
    return tuple(dishes[dish] for dish in best_first(scores))
