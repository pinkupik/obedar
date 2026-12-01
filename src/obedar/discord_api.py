"""The few Discord REST calls that setup needs."""

from dataclasses import dataclass
from typing import Any

import httpx

API = "https://discord.com/api/v10"
USER_AGENT = "DiscordBot (https://github.com/pinkupik/obedar, 0.1)"
TIMEOUT_S = 30
TEXT_CHANNEL = 0
# View Channel + Send Messages + Embed Links
PERMISSIONS = 1024 + 2048 + 16384


@dataclass(frozen=True)
class Application:
    id: str
    owner_id: int | None
    owner_name: str
    public: bool

    @property
    def invite_url(self) -> str:
        return (
            f"https://discord.com/oauth2/authorize?client_id={self.id}"
            f"&scope=bot&permissions={PERMISSIONS}"
        )


@dataclass(frozen=True)
class Channel:
    id: int
    label: str


class DiscordApi:
    def __init__(self, token: str) -> None:
        self._client = httpx.Client(
            headers={"Authorization": f"Bot {token}", "User-Agent": USER_AGENT}, timeout=TIMEOUT_S
        )

    def application(self) -> Application:
        raw = self._get("/applications/@me")
        # An application owned by a team has no single person as its owner.
        owner = None if raw.get("team") else raw.get("owner")
        return Application(
            id=raw["id"],
            owner_id=int(owner["id"]) if owner else None,
            owner_name=owner["username"] if owner else "",
            public=raw.get("bot_public", False),
        )

    def text_channels(self) -> list[Channel]:
        return [
            Channel(int(channel["id"]), f"{guild['name']} / #{channel['name']}")
            for guild in self._get("/users/@me/guilds")
            for channel in self._get(f"/guilds/{guild['id']}/channels")
            if channel["type"] == TEXT_CHANNEL
        ]

    def can_see(self, channel: Channel) -> bool:
        return self._client.get(f"{API}/channels/{channel.id}").is_success

    def _get(self, path: str) -> Any:
        response = self._client.get(API + path)
        response.raise_for_status()
        return response.json()
