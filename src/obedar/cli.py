"""Command line entry point."""

import argparse
import json
import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

from obedar.api import DEFAULT_TIME_SPAN, CanteenApi, start_anonymous_session
from obedar.auth import log_in, retry_login
from obedar.bot import run as run_bot
from obedar.config import CONFIG_FILE, Config, load_config
from obedar.errors import EXPECTED_ERRORS
from obedar.evaluate import leave_one_out
from obedar.ordering import OrderRequest, check_order, place_order
from obedar.picks import available_options, rank_options
from obedar.setup import run_setup
from obedar.taste import load_rankings

TIME_SPANS = ("DAY", "WEEK", DEFAULT_TIME_SPAN)


def main() -> int:
    args = _parse_args()
    if args.command is run_setup:
        return run_setup(args.config)
    if not args.config.exists():
        print(f"error: {args.config} not found, run: obedar setup", file=sys.stderr)
        return 1
    try:
        args.command(load_config(args.config), args)
    except EXPECTED_ERRORS as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="obedar")
    parser.add_argument("--config", type=Path, default=CONFIG_FILE)
    commands = parser.add_subparsers(required=True)

    setup = commands.add_parser("setup", help="ask for everything needed and check it")
    setup.set_defaults(command=run_setup)

    login = commands.add_parser("login", help="test the login and lift a block")
    login.set_defaults(command=_login)

    menu = commands.add_parser("menu", help="print the orderable menus and your orders as JSON")
    menu.add_argument("--time-span", choices=TIME_SPANS, default=DEFAULT_TIME_SPAN)
    menu.set_defaults(command=_menu)

    evaluate = commands.add_parser("evaluate", help="test the picker on your own rankings")
    evaluate.add_argument("--model", help="try another model than the configured one")
    evaluate.set_defaults(command=_evaluate)

    rank = commands.add_parser("rank", help="predict your ranking of each available day")
    rank.add_argument("--canteen", required=True)
    rank.add_argument("--from", dest="start", type=date.fromisoformat, required=True)
    rank.add_argument("--to", dest="end", type=date.fromisoformat, required=True)
    rank.set_defaults(command=_rank)

    order = commands.add_parser("order", help="check one order; add --place to really order")
    order.add_argument("--canteen", required=True)
    order.add_argument("--day", type=date.fromisoformat, required=True)
    order.add_argument("--meal-id", type=int, required=True)
    order.add_argument("--product-id", type=int, required=True)
    order.add_argument("--place", action="store_true", help="spend money")
    order.set_defaults(command=_order)

    bot = commands.add_parser("bot", help="run the Discord bot")
    bot.set_defaults(command=_bot)
    return parser.parse_args()


def _login(config: Config, _args: argparse.Namespace) -> None:
    retry_login(config.site, config.login)
    print("login works")


def _menu(config: Config, args: argparse.Namespace) -> None:
    api = CanteenApi(config.site, log_in(config.site, config.login))
    canteens = dict.fromkeys(day.canteen for day in config.days)
    result = {
        "menus": {name: api.menu(api.canteen_id(name), args.time_span) for name in canteens},
        "orders": api.orders(),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


def _evaluate(config: Config, args: argparse.Namespace) -> None:
    llm = replace(config.llm, model=args.model or config.llm.model)
    guide = config.taste.preferences_file.read_text(encoding="utf-8")
    results = leave_one_out(llm, guide, load_rankings(config.taste.rankings_file))
    for result in results:
        print(
            f"{result.actual.label}: {result.correct_pairs}/{result.pairs} pairs, "
            f"top {'hit' if result.top_hit else 'MISS'}"
        )
        if result.predicted != list(result.actual.dishes):
            for dish in result.predicted:
                print(f"    {result.actual.dishes.index(dish) + 1}  {dish}")
    print(
        f"{llm.model}: {sum(r.correct_pairs for r in results)}/"
        f"{sum(r.pairs for r in results)} pairs, "
        f"{sum(r.top_hit for r in results)}/{len(results)} top picks"
    )


def _rank(config: Config, args: argparse.Namespace) -> None:
    public_api = CanteenApi(config.site, start_anonymous_session(config.site))
    names = public_api.dish_names(args.start, args.end)
    api = CanteenApi(config.site, log_in(config.site, config.login))
    canteen_id = api.canteen_id(args.canteen)
    for offset in range((args.end - args.start).days + 1):
        day = args.start + timedelta(days=offset)
        options = available_options(config, api, canteen_id, day, names)
        if options:
            print(day)
            for place, option in enumerate(rank_options(config, options), start=1):
                print(f"  {place}. {option.dish}")


def _order(config: Config, args: argparse.Namespace) -> None:
    api = CanteenApi(config.site, log_in(config.site, config.login))
    request = OrderRequest(api.canteen_id(args.canteen), args.day, args.meal_id, args.product_id)
    item = check_order(api, request, config.ordering)
    print(f"{args.day} {args.canteen}: {item['product']['name']}, {item['price']:.2f} Kč")
    if not args.place:
        print("dry run, nothing ordered")
        return
    print("ordered:", json.dumps(place_order(api, request, item), ensure_ascii=False))
    print(f"balance: {api.balance():.2f} Kč")


def _bot(config: Config, _args: argparse.Namespace) -> None:
    run_bot(config)


if __name__ == "__main__":
    sys.exit(main())
