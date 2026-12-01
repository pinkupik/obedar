from datetime import date

import pytest

from obedar.api import ApiError
from obedar.config import Ordering
from obedar.ordering import (
    OrderRefused,
    OrderRequest,
    OrderUnconfirmed,
    cancel_order,
    check_order,
    place_order,
    switch_order,
)

RULES = Ordering(max_price=125, auto_order=False, horizon_days=10)
DAY = "2026-12-08"
PORK = OrderRequest(14, date.fromisoformat(DAY), 1, 690)
PASTA = OrderRequest(14, date.fromisoformat(DAY), 2, 1357)


class FakeApi:
    def __init__(self) -> None:
        self.listed: list[dict] = []
        self.money = 500.0
        self.lose_answer = False
        self.reject_order = False
        self.statuses = {690: "AVAILABLE", 1357: "AVAILABLE"}
        self.prices = {690: 104.04, 1357: 105.04}
        self.creates = 0
        self.cancels = 0

    def orders(self):
        return list(self.listed)

    def balance(self):
        return self.money

    def menu(self, _canteen_id):
        return {
            "menu": [
                {
                    "date": DAY,
                    "mealId": meal,
                    "status": self.statuses[product],
                    "price": self.prices[product],
                    "product": {"id": product},
                }
                for meal, product in ((1, 690), (2, 1357))
            ]
        }

    def create_order(self, price, item):
        self.creates += 1
        if self.reject_order:
            raise ApiError("needs your confirmation on the site")
        self.listed.append(
            {
                "id": self.creates,
                "date": DAY,
                "mealId": item["mealId"],
                "productId": item["productId"],
                "canteenId": item["canteenId"],
                "cancelStatus": "POSSIBLE",
            }
        )
        if self.lose_answer:
            raise ApiError("answer lost")

    def cancel_order(self, order_id):
        self.cancels += 1
        self.listed = [o for o in self.listed if o["id"] != order_id]


def order(api, request=PORK):
    return place_order(api, request, check_order(api, request, RULES))


def test_places_once_and_confirms():
    api = FakeApi()
    assert order(api)["productId"] == 690
    assert api.creates == 1


def test_lost_answer_is_not_retried():
    api = FakeApi()
    api.lose_answer = True
    assert order(api)["productId"] == 690
    assert api.creates == 1


def test_rejected_order_is_reported():
    api = FakeApi()
    api.reject_order = True
    with pytest.raises(OrderUnconfirmed, match="confirmation"):
        order(api)
    assert api.creates == 1


@pytest.mark.parametrize(
    "change",
    [
        lambda api: api.statuses.update({690: "SOLD_OUT"}),
        lambda api: api.prices.update({690: 126}),
        lambda api: setattr(api, "money", 50),
        lambda api: api.listed.append({"date": DAY}),
    ],
)
def test_refuses(change):
    api = FakeApi()
    change(api)
    with pytest.raises(OrderRefused):
        check_order(api, PORK, RULES)


def test_cancel_removes_the_order():
    api = FakeApi()
    cancel_order(api, order(api)["id"])
    assert api.listed == []


def test_cancel_refused_after_cutoff():
    api = FakeApi()
    placed = order(api)
    api.listed[0]["cancelStatus"] = "FOR_EXCHANGE"
    with pytest.raises(OrderRefused):
        cancel_order(api, placed["id"])
    assert api.cancels == 0


def test_switch_replaces_the_order():
    api = FakeApi()
    switch_order(api, order(api)["id"], PASTA, RULES)
    assert [o["productId"] for o in api.listed] == [1357]


def test_switch_to_sold_out_keeps_the_old_order():
    api = FakeApi()
    placed = order(api)
    api.statuses[1357] = "SOLD_OUT"
    with pytest.raises(OrderRefused):
        switch_order(api, placed["id"], PASTA, RULES)
    assert [o["productId"] for o in api.listed] == [690]


def test_refused_after_cancelling_orders_the_old_dish_again():
    api = FakeApi()
    placed = order(api)
    real_cancel = api.cancel_order

    def cancel_then_sell_out(order_id):
        real_cancel(order_id)
        api.statuses[1357] = "SOLD_OUT"

    api.cancel_order = cancel_then_sell_out
    with pytest.raises(OrderRefused, match="ordered again"):
        switch_order(api, placed["id"], PASTA, RULES)
    assert [o["productId"] for o in api.listed] == [690]


def test_uncertain_new_order_is_never_followed_by_another():
    api = FakeApi()
    placed = order(api)
    api.reject_order = True
    with pytest.raises(OrderUnconfirmed):
        switch_order(api, placed["id"], PASTA, RULES)
    assert api.creates == 2


def test_own_dish_over_the_cap_is_restored_too():
    api = FakeApi()
    placed = order(api)
    api.prices[690] = 130
    real_cancel = api.cancel_order

    def cancel_then_sell_out(order_id):
        real_cancel(order_id)
        api.statuses[1357] = "SOLD_OUT"

    api.cancel_order = cancel_then_sell_out
    with pytest.raises(OrderRefused, match="ordered again"):
        switch_order(api, placed["id"], PASTA, RULES)
    assert [o["productId"] for o in api.listed] == [690]


def test_failed_restore_says_the_order_is_gone():
    api = FakeApi()
    placed = order(api)
    real_cancel = api.cancel_order

    def cancel_then_break(order_id):
        real_cancel(order_id)
        api.statuses[1357] = "SOLD_OUT"
        api.reject_order = True

    api.cancel_order = cancel_then_break
    with pytest.raises(OrderUnconfirmed, match="could not be restored"):
        switch_order(api, placed["id"], PASTA, RULES)
    assert api.listed == []
