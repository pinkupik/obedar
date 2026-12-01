"""Places one order, guarded by checks before and after."""

from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx

from obedar.api import AVAILABLE, ApiError, CanteenApi
from obedar.config import Ordering

ONE_PORTION = 1
ISO_DATE_LENGTH = len("2026-01-31")
CANCEL_POSSIBLE = "POSSIBLE"


class OrderRefused(Exception):
    """A check failed, so nothing was ordered."""


class OrderUnconfirmed(Exception):
    """The order was sent but does not show in the order list; a person must look."""


CHECK_FAILURES = (OrderRefused, ApiError, httpx.HTTPError)


@dataclass(frozen=True)
class OrderRequest:
    canteen_id: int
    day: date
    meal_id: int
    product_id: int


def check_order(api: CanteenApi, request: OrderRequest, rules: Ordering) -> dict[str, Any]:
    """Return the current menu item, or raise OrderRefused."""
    if any(order["date"].startswith(str(request.day)) for order in api.orders()):
        raise OrderRefused(f"you already have an order for {request.day}")
    item = _check_dish(api, request, rules)
    balance = api.balance()
    if item["price"] > balance:
        raise OrderRefused(f"price {item['price']} Kč is over the balance of {balance} Kč")
    return item


def place_order(api: CanteenApi, request: OrderRequest, item: dict[str, Any]) -> dict[str, Any]:
    """Send the order once, never retrying, and return it as the order list shows it."""
    problem: Exception | None = None
    try:
        api.create_order(
            price=item["price"],
            item={
                "mealId": request.meal_id,
                "date": str(request.day),
                "quantity": ONE_PORTION,
                "productId": request.product_id,
                "canteenId": request.canteen_id,
            },
        )
    except (ApiError, httpx.HTTPError) as error:
        # A lost answer does not mean a lost order: the order list decides.
        problem = error
    for order in api.orders():
        same_dish = order["mealId"] == request.meal_id and order["productId"] == request.product_id
        if same_dish and order["date"].startswith(str(request.day)):
            return order
    raise OrderUnconfirmed(f"order not in the order list; server said: {problem or 'success'}")


def cancel_order(api: CanteenApi, order_id: int) -> None:
    """Cancel only an order the site still lets you cancel outright."""
    order = next((o for o in api.orders() if o["id"] == order_id), None)
    if order is None:
        raise OrderRefused("that order is not in your order list")
    if order["cancelStatus"] != CANCEL_POSSIBLE:
        raise OrderRefused(f"the site no longer allows cancelling ({order['cancelStatus']})")
    problem: Exception | None = None
    try:
        api.cancel_order(order_id)
    except (ApiError, httpx.HTTPError) as error:
        problem = error
    if any(o["id"] == order_id for o in api.orders()):
        raise OrderUnconfirmed(f"order is still listed; server said: {problem or 'success'}")


def switch_order(
    api: CanteenApi, order_id: int, request: OrderRequest, rules: Ordering
) -> dict[str, Any]:
    """Cancel an order and place another for the same day.

    The new dish is checked before anything is cancelled. If it is refused after that,
    the previous dish is ordered again. It is not ordered again when the new order may
    have gone through, because that could order two meals.
    """
    _check_dish(api, request, rules)
    previous = _order_request(api, order_id)
    cancel_order(api, order_id)
    try:
        item = check_order(api, request, rules)
    except CHECK_FAILURES as error:
        _restore(api, previous, error)
        raise OrderRefused(f"{error}; your previous dish was ordered again") from error
    return place_order(api, request, item)


def _restore(api: CanteenApi, previous: OrderRequest, reason: Exception) -> None:
    # It was your own order, so the price cap and menu status do not apply to it.
    try:
        place_order(api, previous, _find_item(api, previous))
    except (*CHECK_FAILURES, OrderUnconfirmed) as error:
        raise OrderUnconfirmed(
            f"{reason}; the previous order was cancelled and could not be restored: {error}"
        ) from error


def _order_request(api: CanteenApi, order_id: int) -> OrderRequest:
    order = next((o for o in api.orders() if o["id"] == order_id), None)
    if order is None:
        raise OrderRefused("that order is not in your order list")
    return OrderRequest(
        order["canteenId"],
        date.fromisoformat(order["date"][:ISO_DATE_LENGTH]),
        order["mealId"],
        order["productId"],
    )


def _check_dish(api: CanteenApi, request: OrderRequest, rules: Ordering) -> dict[str, Any]:
    item = _find_item(api, request)
    if item["status"] != AVAILABLE:
        raise OrderRefused(f"dish is {item['status']}, not {AVAILABLE}")
    if item["price"] > rules.max_price:
        raise OrderRefused(f"price {item['price']} Kč is over the {rules.max_price} Kč cap")
    return item


def _find_item(api: CanteenApi, request: OrderRequest) -> dict[str, Any]:
    for item in api.menu(request.canteen_id)["menu"]:
        if (
            item["date"] == str(request.day)
            and item["mealId"] == request.meal_id
            and (item.get("product") or {}).get("id") == request.product_id
        ):
            return item
    raise OrderRefused("dish is not on the menu")
