import asyncio
import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import httpx
import pytest

from obedar import bot
from obedar.bot import Bot, Obedar, PickView, describe
from obedar.config import load_config
from obedar.llm import LlmError
from obedar.ordering import OrderRefused, OrderUnconfirmed
from obedar.picks import Option, Pick
from tests.test_ordering import DAY, FakeApi

OPTIONS = (Option(1, 690, "Vepřová plec", 104.04), Option(2, 1357, "Špagety", 105.04))
CONFIG = Path(__file__).parent.parent / "src/obedar/templates/config.toml"


@pytest.fixture
def obedar(tmp_path):
    config = load_config(CONFIG)
    config = replace(
        config,
        taste=replace(config.taste, corrections_file=tmp_path / "corrections.json"),
        discord=replace(config.discord, picks_file=tmp_path / "picks.json"),
    )
    obedar, api = Obedar(config), FakeApi()
    obedar.api = lambda: api
    obedar.fake = api
    obedar.save(Pick(DAY, "Menza Budeč", 14, OPTIONS))
    return obedar


def test_order_switch_and_cancel(obedar):
    assert obedar.order(DAY, 690).ordered_product_id == 690
    assert obedar.order(DAY, 1357).ordered_product_id == 1357
    assert [o["productId"] for o in obedar.fake.listed] == [1357]
    assert obedar.cancel(DAY).order_id is None
    assert obedar.fake.listed == []
    with pytest.raises(OrderRefused):
        obedar.cancel(DAY)


def test_failed_switch_is_shown_as_unordered(obedar):
    obedar.order(DAY, 690)
    obedar.fake.reject_order = True
    with pytest.raises(OrderUnconfirmed):
        obedar.order(DAY, 1357)
    assert obedar.picks()[DAY].order_id is None


def test_network_failure_after_cancel_restores_the_old_dish(obedar):
    obedar.order(DAY, 690)
    balance = obedar.fake.balance

    def offline():
        obedar.fake.balance = balance
        raise httpx.ConnectError("offline")

    obedar.fake.balance = offline
    with pytest.raises(OrderRefused, match="ordered again"):
        obedar.order(DAY, 1357)
    pick = obedar.picks()[DAY]
    assert pick.ordered_product_id == 690
    assert [o["id"] for o in obedar.fake.listed] == [pick.order_id]


def test_remember_does_not_order(obedar):
    obedar.remember(DAY, 1357)
    saved = json.loads(obedar.config.taste.corrections_file.read_text())
    assert saved[DAY][0]["name"] == "Špagety"
    assert obedar.fake.creates == 0


def test_message_lists_everything_with_prices(obedar):
    text = describe(obedar.order(DAY, 690)).description
    assert "✅ Vepřová plec – **104 Kč**" in text
    assert "2. Špagety – **105 Kč**" in text


def test_controls_survive_restart(obedar):
    async def build():
        return PickView(Bot(obedar), obedar.picks()[DAY])

    view = asyncio.run(build())
    assert view.is_persistent()
    assert len(view.children) == 4


def test_same_dish_is_not_reordered(obedar):
    first = obedar.order(DAY, 690)
    assert obedar.order(DAY, 690) == first
    assert (obedar.fake.creates, obedar.fake.cancels) == (1, 0)


def test_late_order_is_adopted_after_an_unconfirmed_switch(obedar):
    obedar.order(DAY, 690)
    create, orders = obedar.fake.create_order, obedar.fake.orders
    hidden = []

    def slow_create(price, item):
        create(price, item)
        hidden.append(obedar.fake.listed.pop())

    obedar.fake.create_order = slow_create
    with pytest.raises(OrderUnconfirmed):
        obedar.order(DAY, 1357)
    obedar.fake.listed += hidden
    assert orders()[0]["productId"] == 1357
    assert obedar.order(DAY, 1357).ordered_product_id == 1357
    assert obedar.fake.creates == 2


def test_cancelled_on_the_site_is_noticed(obedar):
    obedar.order(DAY, 690)
    obedar.fake.listed.clear()
    with pytest.raises(OrderRefused, match="no order"):
        obedar.cancel(DAY)
    assert obedar.picks()[DAY].order_id is None


@pytest.mark.parametrize("fails_in", ["ranking", "ordering"])
def test_one_failing_day_does_not_stop_the_others(obedar, monkeypatch, fails_in):
    obedar.config = replace(
        obedar.config, ordering=replace(obedar.config.ordering, auto_order=True)
    )
    obedar.config.discord.picks_file.unlink()
    days = [date(2099, 12, 8), date(2099, 12, 15)]
    ordered = []

    def build(_config, _api, _names, canteen, day):
        if fails_in == "ranking" and day == days[0]:
            raise LlmError("busy")
        return Pick(str(day), canteen, 14, OPTIONS)

    def order(_api, pick, _product_id):
        if fails_in == "ordering" and pick.day == str(days[0]):
            raise OrderRefused("too dear")
        ordered.append(pick.day)

    monkeypatch.setattr(bot, "new_days", lambda *_args: [("Menza Budeč", day) for day in days])
    monkeypatch.setattr(bot, "build_pick", build)
    monkeypatch.setattr(bot, "start_anonymous_session", lambda _site: "t")
    monkeypatch.setattr(bot.CanteenApi, "dish_names", lambda *_args: {})
    obedar._order = order
    problems = obedar.discover()
    assert len(problems) == 1 and problems[0].startswith(str(days[0]))
    assert ordered == [str(days[1])]
    # A day whose ranking failed is tried again; one whose order failed is not.
    assert (str(days[0]) in obedar.picks()) == (fails_in == "ordering")


def test_days_are_announced_even_when_the_check_fails(obedar):
    async def run():
        client = Bot(obedar)
        sent = []

        class Channel:
            async def send(self, **kwargs):
                sent.append(kwargs["embed"].title)

        async def channel():
            return Channel()

        def broken():
            raise LlmError("busy")

        client._channel, obedar.discover = channel, broken
        with pytest.raises(LlmError):
            await client._check_once()
        with pytest.raises(LlmError):
            await client._check_once()
        return sent

    assert asyncio.run(run()) == [f"{DAY} · Menza Budeč"]


def test_no_error_escapes_the_check_loop(obedar):
    async def run():
        client = Bot(obedar)
        warnings = []

        async def broken():
            raise KeyError("site changed")

        async def warn(text, ping):
            warnings.append((text, ping))

        async def ready():
            pass

        client._check_once, client._warn, client.wait_until_ready = broken, warn, ready
        await client.check()
        return warnings

    assert len(asyncio.run(run())) == 1
