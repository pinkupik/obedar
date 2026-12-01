"""Failures that are reported to the person instead of crashing the program."""

import httpx

from obedar.api import ApiError
from obedar.auth import LoginRequired
from obedar.llm import LlmError
from obedar.ordering import OrderRefused, OrderUnconfirmed

EXPECTED_ERRORS = (
    ApiError,
    LlmError,
    LoginRequired,
    OrderRefused,
    OrderUnconfirmed,
    httpx.HTTPError,
)
