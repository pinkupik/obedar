"""Loads and validates config.toml."""

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
CONFIG_DIR = Path("~/.config/obedar").expanduser()
CONFIG_FILE = CONFIG_DIR / "config.toml"


@dataclass(frozen=True)
class Site:
    base_url: str
    api_path: str
    request_timeout_s: float

    @property
    def api_url(self) -> str:
        return self.base_url + self.api_path


@dataclass(frozen=True)
class Login:
    login_file: Path
    blocked_file: Path


@dataclass(frozen=True)
class Llm:
    base_url: str
    key_file: Path
    model: str
    timeout_s: float
    max_attempts: int
    retry_wait_s: float


@dataclass(frozen=True)
class Taste:
    preferences_file: Path
    rankings_file: Path
    corrections_file: Path
    banned_words: tuple[str, ...]


@dataclass(frozen=True)
class Ordering:
    max_price: float
    auto_order: bool
    horizon_days: int


@dataclass(frozen=True)
class Discord:
    token_file: Path
    owner_id: int
    channel_id: int
    picks_file: Path
    check_interval_hours: float


@dataclass(frozen=True)
class Day:
    weekday: str
    canteen: str

    def __post_init__(self) -> None:
        if self.weekday not in WEEKDAYS:
            raise ValueError(f"unknown weekday {self.weekday!r}")


@dataclass(frozen=True)
class Config:
    site: Site
    login: Login
    llm: Llm
    taste: Taste
    ordering: Ordering
    discord: Discord
    days: tuple[Day, ...]


def load_config(path: Path) -> Config:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    sections = {name: _with_paths(raw[name], path.parent) for name in _SECTIONS}
    sections["taste"]["banned_words"] = tuple(sections["taste"]["banned_words"])
    return Config(
        **{name: section(**sections[name]) for name, section in _SECTIONS.items()},
        days=tuple(Day(**day) for day in raw.get("days", [])),
    )


_SECTIONS: dict[str, Any] = {
    "site": Site,
    "login": Login,
    "llm": Llm,
    "taste": Taste,
    "ordering": Ordering,
    "discord": Discord,
}


def _with_paths(section: dict[str, Any], base: Path) -> dict[str, Any]:
    return {
        key: base / Path(value).expanduser() if key.endswith("_file") else value
        for key, value in section.items()
    }
