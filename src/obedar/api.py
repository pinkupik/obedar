"""Client for the canteen API."""

from datetime import date
from typing import Any

import httpx

from obedar.config import Site

SESSION_HEADER = "X-SESSION-TOKEN"
CANTEEN_API = "/canteen/1.0"
BALANCE_PATH = "/customerInfo/1.0/balance"
DEFAULT_TIME_SPAN = "TIMESPAN"
AVAILABLE = "AVAILABLE"
# The server wants a person to confirm something. Never overridden.
HTTP_CONFIRMATION_NEEDED = 449


class ApiError(Exception):
    """The canteen API answered with an error."""


def error_message(body: Any, default: str) -> str:
    error = body.get("error") if isinstance(body, dict) else None
    return error.get("message", default) if isinstance(error, dict) else default


def start_anonymous_session(site: Site) -> str:
    response = httpx.post(
        f"{site.api_url}/core/1.0/sessionStart", json={}, timeout=site.request_timeout_s
    )
    response.raise_for_status()
    return response.json()["sessionToken"]


class CanteenApi:
    def __init__(self, site: Site, session_token: str) -> None:
        self._client = httpx.Client(
            base_url=site.api_url,
            headers={SESSION_HEADER: session_token},
            timeout=site.request_timeout_s,
        )

    def canteen_names(self) -> list[str]:
        return [canteen["name"] for canteen in self._get("/canteenList")]

    def canteen_id(self, name: str) -> int:
        ids = {canteen["name"]: canteen["id"] for canteen in self._get("/canteenList")}
        if name not in ids:
            raise ApiError(f"no canteen named {name!r}; known: {', '.join(sorted(ids))}")
        return ids[name]

    def dish_names(self, start: date, end: date) -> dict[int, str]:
        """Public dish names by product ID, in the session's language.

        One canteen's public board omits closed or sold-out dishes, so this
        collects from all of them.
        """
        names: dict[int, str] = {}
        for canteen in self._get("/canteenList"):
            boards = self._get(
                "/menuBoard", canteenIds=canteen["id"], **{"from": str(start), "to": str(end)}
            )
            names |= {
                item["product"]["id"]: item["product"]["name"]
                for board in boards
                for item in board["menu"]
                if item.get("product")
            }
        return names

    def menu(self, canteen_id: int, time_span: str = DEFAULT_TIME_SPAN) -> Any:
        return self._get("/menu", canteenId=canteen_id, timeSpan=time_span)

    def orders(self) -> Any:
        return self._get("/orderList")

    def balance(self) -> float:
        return self._read(self._client.get(BALANCE_PATH))["balance"]

    def create_order(self, price: float, item: dict[str, Any]) -> None:
        body = self._read(
            self._client.post(f"{CANTEEN_API}/orderCreate", json={"price": price, "item": item})
        )
        if not body.get("success"):
            raise ApiError(f"order not accepted: {body}")

    def cancel_order(self, order_id: int) -> None:
        body = self._read(
            self._client.post(f"{CANTEEN_API}/orderCancel", json={"orderId": order_id})
        )
        if not body.get("success"):
            raise ApiError(f"cancellation not accepted: {body}")

    def _get(self, path: str, **params: Any) -> Any:
        return self._read(self._client.get(CANTEEN_API + path, params=params))

    @staticmethod
    def _read(response: httpx.Response) -> Any:
        try:
            body = response.json()
        except ValueError as error:
            raise ApiError(f"HTTP {response.status_code}: not JSON") from error
        if response.is_error:
            message = error_message(body, response.text)
            if response.status_code == HTTP_CONFIRMATION_NEEDED:
                message = f"needs your confirmation on the site: {message}"
            raise ApiError(message)
        return body
