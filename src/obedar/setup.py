"""Interactive setup: guides through each step, checks it and writes the config directory."""

import json
import re
from collections.abc import Callable, Sequence
from getpass import getpass
from importlib.resources import files
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from obedar.api import CanteenApi, start_anonymous_session
from obedar.auth import Credentials, submit_login
from obedar.config import WEEKDAYS, Config, load_config
from obedar.discord_api import Application, Channel, DiscordApi
from obedar.errors import EXPECTED_ERRORS
from obedar.storage import write_private

TEMPLATES = ("preferences.md", "rankings.toml")
WORKDAYS = WEEKDAYS[:5]
TIMEOUT_S = 30
NO_KEY = "none"

LOGIN_HELP = """\
1/4 Canteen login: the username and password for the canteen site, not your CAS login.
  If you do not know the password, see "Canteen login" in the README."""

LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")

LLM_HELP = """\
2/4 Language model. The default is Ollama on this computer, free and private:
  1. Install it from https://ollama.com
  2. Run: ollama pull gemma4:e4b
  Any other OpenAI-compatible API works too, just enter its address."""

DISCORD_HELP = """\
3/4 Discord bot.
  1. Open https://discord.com/developers/applications and choose New Application.
  2. Open Bot, choose Reset Token and copy the token. No privileged intents are needed.
  3. Turn off "Public Bot" so that nobody else can add your bot."""


def run_setup(config_file: Path) -> int:
    """Every step can be skipped with Enter when it was done before."""
    if not config_file.exists():
        write_private(config_file, _template("config.toml"))
    for name in TEMPLATES:
        if not (config_file.parent / name).exists():
            write_private(config_file.parent / name, _template(name))
    print("Secrets are not shown while you type. Press Enter to keep a saved value.\n")
    for step in (_login_step, _llm_step, _discord_step, _days_step):
        try:
            step(config_file, load_config(config_file))
        except EXPECTED_ERRORS as error:
            print(f"  skipped: {error}")
        print()
    return _report(load_config(config_file))


def _login_step(_config_file: Path, config: Config) -> None:
    print(LOGIN_HELP)
    path = config.login.login_file
    username = input(f"Username{_keep_hint(path)}: ").strip()
    if not username:
        return
    credentials = Credentials(username, getpass("Password: "))
    if _works(lambda: submit_login(config.site, credentials)):
        write_private(path, credentials.serialize())
        config.login.blocked_file.unlink(missing_ok=True)


def _llm_step(config_file: Path, config: Config) -> None:
    print(LLM_HELP)
    path = config.llm.key_file
    base_url = input(f"API address (Enter for {config.llm.base_url}): ").strip().rstrip("/")
    base_url = base_url or config.llm.base_url
    # A saved key belongs to its own service, so a new address needs a new key.
    hint = _keep_hint(path) if base_url == config.llm.base_url else ""
    local = urlsplit(base_url).hostname in LOCAL_HOSTS
    key = NO_KEY if local else getpass(f"API key{hint}: ").strip()
    if not key:
        print("  unchanged")
        return
    models: list[str] = []
    if not _works(lambda: models.extend(_models(base_url, key))):
        return
    model = config.llm.model
    if model not in models:
        model = models[_choose_index("Model", models)]
    _update(config_file, base_url=base_url, model=model)
    write_private(path, key)


def _discord_step(config_file: Path, config: Config) -> None:
    print(DISCORD_HELP)
    path = config.discord.token_file
    token = getpass(f"Bot token{_keep_hint(path)}: ").strip()
    if not token:
        return
    api = DiscordApi(token)
    apps: list[Application] = []
    if not _works(lambda: apps.append(api.application())):
        return
    app = apps[0]
    if app.public:
        print('  Note: "Public Bot" is still on.')
    print(f"  4. Add the bot to your server:\n     {app.invite_url}")
    input("     Press Enter when it is added. ")
    channel = _choose_channel(api)
    if channel is None:
        return
    owner_id = app.owner_id or int(_ask("Your Discord user ID: ", _is_number))
    print(f"  Only {app.owner_name or owner_id} will be able to use the buttons.")
    _update(config_file, owner_id=owner_id, channel_id=channel.id)
    write_private(path, token)


def _choose_channel(api: DiscordApi) -> Channel | None:
    channels = api.text_channels()
    if not channels:
        print("  not saved: the bot is in no server yet, add it and run setup again")
        return None
    labels = [channel.label for channel in channels]
    channel = channels[_choose_index("Channel (best one only you can see)", labels)]
    if not api.can_see(channel):
        print(
            "  not saved: the bot cannot see that channel. Add it under Edit Channel >"
            " Permissions and run setup again"
        )
        return None
    return channel


def _days_step(config_file: Path, config: Config) -> None:
    print("4/4 Where do you eat?")
    if config.days:
        print(f"  Keeping your days. Change them in {config_file}")
        return
    api = CanteenApi(config.site, start_anonymous_session(config.site))
    canteens = api.canteen_names()
    _list(canteens)
    text = config_file.read_text(encoding="utf-8")
    for weekday in WORKDAYS:
        answer = _ask(
            f"Number for {weekday} (Enter for none): ",
            lambda given: given == "" or _is_choice(given, canteens),
        )
        if answer:
            canteen = json.dumps(canteens[int(answer) - 1], ensure_ascii=False)
            text += f'\n[[days]]\nweekday = "{weekday}"\ncanteen = {canteen}\n'
    write_private(config_file, text)


def _report(config: Config) -> int:
    missing = [
        label
        for label, done in (
            ("canteen login", config.login.login_file.exists()),
            ("language model", config.llm.key_file.exists()),
            ("Discord bot", config.discord.token_file.exists()),
            ("days", bool(config.days)),
        )
        if not done
    ]
    if missing:
        print(f"Still missing: {', '.join(missing)}. Run setup again.")
        return 1
    print(
        f"All set. Describe your taste in {config.taste.preferences_file}\n"
        "then start the bot with: uv run obedar bot"
    )
    return 0


def _models(base_url: str, key: str) -> list[str]:
    headers = {"Authorization": f"Bearer {key}"}
    response = httpx.get(f"{base_url}/models", headers=headers, timeout=TIMEOUT_S)
    response.raise_for_status()
    models = sorted(model["id"] for model in response.json()["data"])
    if not models:
        raise ValueError("no models there yet, for Ollama run: ollama pull <model>")
    return models


def _update(config_file: Path, **values: Any) -> None:
    text = config_file.read_text(encoding="utf-8")
    for key, value in values.items():
        line = f"{key} = {json.dumps(value)}"
        # The LLM's base_url, not the canteen's.
        section, start = ("[llm]", text.index("[llm]")) if key == "base_url" else ("", 0)
        pattern = re.compile(rf"^{key} = .*$", re.MULTILINE)
        head, tail = text[: start + len(section)], text[start + len(section) :]
        text = head + pattern.sub(lambda _match, line=line: line, tail, count=1)
    write_private(config_file, text)


def _template(name: str) -> str:
    return (files("obedar.templates") / name).read_text(encoding="utf-8")


def _works(check: Callable[[], object]) -> bool:
    try:
        check()
    except Exception as error:  # any failure is shown to the person, who can rerun setup
        print(f"  not saved: {error}")
        return False
    print("  works")
    return True


def _choose_index(label: str, choices: Sequence[str]) -> int:
    _list(choices)
    answer = _ask(f"{label}, number: ", lambda given: _is_choice(given, choices))
    return int(answer) - 1


def _list(choices: Sequence[str]) -> None:
    for number, choice in enumerate(choices, start=1):
        print(f"  {number}. {choice}")


def _is_choice(given: str, choices: Sequence[str]) -> bool:
    return _is_number(given) and 1 <= int(given) <= len(choices)


def _is_number(given: str) -> bool:
    return given.isascii() and given.isdigit()


def _ask(prompt: str, valid: Callable[[str], bool]) -> str:
    while not valid(answer := input(prompt).strip()):
        print("  not valid, try again")
    return answer


def _keep_hint(path: Path) -> str:
    return " (Enter keeps the saved one)" if path.exists() else ""
