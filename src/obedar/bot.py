"""Discord bot: announces picks and lets the owner correct, order or cancel them."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import date
from functools import partial
from typing import Any

import discord
from discord.ext import tasks

from obedar.api import CanteenApi, start_anonymous_session
from obedar.auth import LoginRequired, log_in
from obedar.config import Config
from obedar.errors import EXPECTED_ERRORS
from obedar.ordering import OrderRefused, cancel_order, check_order, place_order, switch_order
from obedar.picks import Pick, build_pick, load_picks, new_days, reconcile, save_pick
from obedar.taste import remember_correction

log = logging.getLogger(__name__)

MAX_LABEL = 100
CONFIRM_TIMEOUT_S = 300


class Obedar:
    """Blocking canteen work. The bot runs it in threads, one job at a time."""

    def __init__(self, config: Config) -> None:
        self.config = config

    def api(self) -> CanteenApi:
        return CanteenApi(self.config.site, log_in(self.config.site, self.config.login))

    def picks(self) -> dict[str, Pick]:
        return load_picks(self.config.discord.picks_file)

    def save(self, pick: Pick) -> Pick:
        save_pick(self.config.discord.picks_file, pick)
        return pick

    def discover(self) -> list[str]:
        """Save newly published days, ordering the best option when that is switched on.

        Returns what went wrong for single days; the other days are still handled.
        """
        api = self.api()
        self._reconcile_upcoming(api)
        today = date.today()
        days = new_days(self.config, today, set(self.picks()))
        if not days:
            return []
        public_api = CanteenApi(self.config.site, start_anonymous_session(self.config.site))
        names = public_api.dish_names(today, max(day for _, day in days))
        problems = []
        for canteen, day in days:
            try:
                self._offer(api, names, canteen, day)
            except EXPECTED_ERRORS as error:
                problems.append(f"{day}: {error}")
        return problems

    def _offer(self, api: CanteenApi, names: dict[int, str], canteen: str, day: date) -> None:
        pick = build_pick(self.config, api, names, canteen, day)
        if pick is None:
            return
        # Saved before ordering, so a crash cannot make the day look new again.
        self.save(pick)
        if self.config.ordering.auto_order and pick.order_id is None:
            self._order(api, pick, pick.suggested_product_id)

    def order(self, day: str, product_id: int) -> Pick:
        """Order this dish, replacing the day's current order if there is one."""
        api = self.api()
        pick = self.save(reconcile(self.picks()[day], api.orders()))
        if pick.ordered_product_id == product_id:
            return pick
        return self._order(api, pick, product_id)

    def cancel(self, day: str) -> Pick:
        api = self.api()
        pick = self.save(reconcile(self.picks()[day], api.orders()))
        if pick.order_id is None:
            raise OrderRefused("there is no order to cancel")
        cancel_order(api, pick.order_id)
        return self.save(pick.without_order())

    def mark_announced(self, day: str) -> Pick:
        return self.save(replace(self.picks()[day], announced=True))

    def remember(self, day: str, product_id: int) -> Pick:
        pick = self.picks()[day]
        offered = [option.dish for option in pick.options]
        path = self.config.taste.corrections_file
        remember_correction(path, day, pick.option(product_id).dish, offered)
        return pick

    def _order(self, api: CanteenApi, pick: Pick, product_id: int) -> Pick:
        request, rules = pick.request(product_id), self.config.ordering
        try:
            if pick.order_id is None:
                order = place_order(api, request, check_order(api, request, rules))
            else:
                order = switch_order(api, pick.order_id, request, rules)
        except EXPECTED_ERRORS:
            # Whatever happened, show what the site says is ordered.
            self._save_reconciled(api, pick)
            raise
        return self.save(pick.with_order(product_id, order["id"]))

    def _save_reconciled(self, api: CanteenApi, pick: Pick) -> None:
        try:
            self.save(reconcile(pick, api.orders()))
        except EXPECTED_ERRORS as error:
            log.warning("could not read the orders back: %s", error)

    def _reconcile_upcoming(self, api: CanteenApi) -> None:
        orders = api.orders()
        for pick in self.picks().values():
            if date.fromisoformat(pick.day) > date.today():
                self.save(reconcile(pick, orders))


class Bot(discord.Client):
    def __init__(self, obedar: Obedar) -> None:
        super().__init__(intents=discord.Intents.default())
        self.obedar = obedar
        self.lock = asyncio.Lock()
        self.check.change_interval(hours=obedar.config.discord.check_interval_hours)

    async def run_blocking(self, work: Callable[..., Any], *args: Any) -> Any:
        async with self.lock:
            return await asyncio.to_thread(work, *args)

    async def setup_hook(self) -> None:
        for pick in self.obedar.picks().values():
            self.add_view(PickView(self, pick))
        self.check.start()

    @tasks.loop()
    async def check(self) -> None:
        await self.wait_until_ready()
        # An escaping exception would stop this loop for good, so nothing may escape.
        try:
            await self._check_once()
        except EXPECTED_ERRORS as error:
            log.warning("check failed: %s", error)
            await self._warn(f"Could not check the menu: {error}", isinstance(error, LoginRequired))
        except Exception:
            log.exception("check failed unexpectedly")
            await self._warn("The check failed unexpectedly, see the log.", ping=True)

    async def _check_once(self) -> None:
        try:
            for problem in await self.run_blocking(self.obedar.discover):
                await self._warn(problem, ping=True)
        finally:
            # Days found earlier are announced even when looking for new ones fails.
            await self._announce()

    async def _announce(self) -> None:
        channel = await self._channel()
        for pick in self.obedar.picks().values():
            if pick.announced:
                continue
            try:
                await channel.send(embed=describe(pick), view=PickView(self, pick))
                await self.run_blocking(self.obedar.mark_announced, pick.day)
            except Exception:
                log.exception("could not announce %s", pick.day)
                await self._warn(f"Could not announce {pick.day}, see the log.", ping=True)

    async def _warn(self, text: str, ping: bool) -> None:
        mention = f"<@{self.obedar.config.discord.owner_id}> " if ping else ""
        try:
            await (await self._channel()).send(f"{mention}⚠️ {text}")
        except Exception:
            log.exception("could not send a warning")

    async def _channel(self) -> discord.abc.Messageable:
        channel = await self.fetch_channel(self.obedar.config.discord.channel_id)
        if not isinstance(channel, discord.abc.Messageable):
            raise TypeError("channel_id is not a text channel")
        return channel


def describe(pick: Pick) -> discord.Embed:
    lines = [
        f"{'✅' if option.product_id == pick.ordered_product_id else f'{place}.'} "
        f"{option.name} – **{option.price:.0f} Kč**"
        for place, option in enumerate(pick.options, start=1)
    ]
    ordered = pick.order_id is not None
    if not ordered:
        status = "Not ordered, best guess first"
    elif pick.ordered_product_id == pick.suggested_product_id:
        status = "Ordered"
    else:
        status = "Ordered, but another dish than these"
    return discord.Embed(
        title=f"{pick.day} · {pick.canteen}",
        description="\n".join([f"**{status}**", *lines]),
        color=discord.Color.green() if ordered else discord.Color.orange(),
    )


class OwnerView(discord.ui.View):
    def __init__(self, bot: Bot, timeout: float | None) -> None:
        super().__init__(timeout=timeout)
        self.bot = bot

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.bot.obedar.config.discord.owner_id:
            return True
        await interaction.response.send_message("Only the owner can do that.", ephemeral=True)
        return False


class PickView(OwnerView):
    """Controls under an announced day. Custom IDs keep them working after a restart."""

    def __init__(self, bot: Bot, pick: Pick) -> None:
        super().__init__(bot, timeout=None)
        self.day = pick.day
        self._add_select(pick)
        self._add_button("👍 Good pick", "good", discord.ButtonStyle.success, self._good)
        self._add_button("Order / change", "order", discord.ButtonStyle.primary, self._order_best)
        self._add_button("Cancel order", "cancel", discord.ButtonStyle.danger, self._cancel)

    def _add_select(self, pick: Pick) -> None:
        select = discord.ui.Select(
            custom_id=f"obedar:{pick.day}:select",
            placeholder="I'd rather have…",
            options=[
                discord.SelectOption(
                    label=option.name[:MAX_LABEL],
                    description=f"{option.price:.0f} Kč",
                    value=str(option.product_id),
                )
                for option in pick.options
            ],
        )

        async def chosen(interaction: discord.Interaction) -> None:
            await self._ask(interaction, int(select.values[0]))

        select.callback = chosen
        self.add_item(select)

    def _add_button(
        self,
        label: str,
        action: str,
        style: discord.ButtonStyle,
        callback: Callable[[discord.Interaction], Awaitable[None]],
    ) -> None:
        button = discord.ui.Button(
            label=label, style=style, custom_id=f"obedar:{self.day}:{action}"
        )
        button.callback = callback  # type: ignore[method-assign]
        self.add_item(button)

    def _current(self) -> int:
        return self.bot.obedar.picks()[self.day].suggested_product_id

    async def _good(self, interaction: discord.Interaction) -> None:
        work = partial(self.bot.obedar.remember, self.day, self._current())
        await run_action(
            self.bot, interaction, "Remembered 👍", self.day, work, interaction.message
        )

    async def _order_best(self, interaction: discord.Interaction) -> None:
        await self._ask(interaction, self._current())

    async def _ask(self, interaction: discord.Interaction, product_id: int) -> None:
        option = self.bot.obedar.picks()[self.day].option(product_id)
        await interaction.response.send_message(
            f"**{option.name}** ({option.price:.0f} Kč): what should I do?",
            view=ChoiceView(self.bot, self.day, product_id, interaction.message),
            ephemeral=True,
        )

    async def _cancel(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            f"Really cancel the order for {self.day}?",
            view=CancelView(self.bot, self.day, interaction.message),
            ephemeral=True,
        )


class ChoiceView(OwnerView):
    def __init__(
        self, bot: Bot, day: str, product_id: int, announcement: discord.Message | None
    ) -> None:
        super().__init__(bot, timeout=CONFIRM_TIMEOUT_S)
        self.day, self.product_id, self.announcement = day, product_id, announcement

    @discord.ui.button(label="Order it and remember", style=discord.ButtonStyle.primary)
    async def order(self, interaction: discord.Interaction, _button: Any) -> None:
        def work() -> None:
            self.bot.obedar.remember(self.day, self.product_id)
            self.bot.obedar.order(self.day, self.product_id)

        self.stop()
        await run_action(
            self.bot, interaction, "Ordered and remembered ✅", self.day, work, self.announcement
        )

    @discord.ui.button(label="Only remember", style=discord.ButtonStyle.secondary)
    async def only_remember(self, interaction: discord.Interaction, _button: Any) -> None:
        self.stop()
        work = partial(self.bot.obedar.remember, self.day, self.product_id)
        await run_action(
            self.bot,
            interaction,
            "Remembered, order unchanged",
            self.day,
            work,
            self.announcement,
        )


class CancelView(OwnerView):
    def __init__(self, bot: Bot, day: str, announcement: discord.Message | None) -> None:
        super().__init__(bot, timeout=CONFIRM_TIMEOUT_S)
        self.day, self.announcement = day, announcement

    @discord.ui.button(label="Yes, cancel it", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, _button: Any) -> None:
        self.stop()
        work = partial(self.bot.obedar.cancel, self.day)
        await run_action(
            self.bot, interaction, "Order cancelled", self.day, work, self.announcement
        )


async def run_action(
    bot: Bot,
    interaction: discord.Interaction,
    success: str,
    day: str,
    work: Callable[[], object],
    announcement: discord.Message | None,
) -> None:
    """Run slow work after acknowledging the click, then report and refresh the message."""
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        await bot.run_blocking(work)
        answer = success
    except EXPECTED_ERRORS as error:
        log.warning("action failed: %s", error)
        answer = f"⚠️ {error}"
    except Exception:
        log.exception("action failed unexpectedly")
        answer = "⚠️ Failed unexpectedly, see the log. Check your orders on the site."
    # The answer comes first: it must not depend on the old message still existing.
    await interaction.followup.send(answer, ephemeral=True)
    if announcement is not None:
        pick = bot.obedar.picks()[day]
        try:
            await announcement.edit(embed=describe(pick), view=PickView(bot, pick))
        except discord.HTTPException as error:
            log.warning("could not refresh the message for %s: %s", day, error)


def run(config: Config) -> None:
    logging.basicConfig(level=logging.INFO)
    token = config.discord.token_file.read_text(encoding="utf-8").strip()
    Bot(Obedar(config)).run(token, log_handler=None)
