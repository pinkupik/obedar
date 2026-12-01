"""Logs in to the canteen site with its own username and password."""

import os
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from obedar.api import SESSION_HEADER, ApiError, error_message, start_anonymous_session
from obedar.config import Login, Site
from obedar.storage import write_private

LOGIN_PATH = "/customerLogin/1.0/login"
# systemd puts decrypted credentials in this directory.
CREDENTIALS_DIRECTORY = "CREDENTIALS_DIRECTORY"
CREDENTIAL_NAME = "septim-login"
# Client errors that say nothing about the username or password.
NOT_ABOUT_LOGIN = {
    httpx.codes.NOT_FOUND,
    httpx.codes.REQUEST_TIMEOUT,
    httpx.codes.TOO_MANY_REQUESTS,
}


class LoginRequired(Exception):
    """The login is missing, blocked or was rejected; a person has to act."""


class LoginRejected(LoginRequired):
    """The canteen refused the username or password."""


@dataclass(frozen=True)
class Credentials:
    username: str
    password: str = field(repr=False)

    def serialize(self) -> str:
        return f"{self.username}\n{self.password}"


def load_credentials(login: Login) -> Credentials:
    directory = os.environ.get(CREDENTIALS_DIRECTORY)
    from_systemd = Path(directory) / CREDENTIAL_NAME if directory else None
    path = from_systemd if from_systemd and from_systemd.exists() else login.login_file
    if not path.exists():
        raise LoginRequired("no login saved, run: obedar setup")
    username, _, password = path.read_text(encoding="utf-8").partition("\n")
    username, password = username.strip(), password.rstrip("\r\n")
    if not username or not password:
        raise LoginRequired(f"{path.name} must hold the username and password on two lines")
    return Credentials(username, password)


def log_in(site: Site, login: Login) -> str:
    """Return a session token.

    After a rejection this stays blocked until a person retries, so a changed
    password cannot lock the account.
    """
    if login.blocked_file.exists():
        raise LoginRequired("login is blocked after a rejection, fix it and run: obedar login")
    return retry_login(site, login)


def retry_login(site: Site, login: Login) -> str:
    """Log in even if blocked, and update the block. Only for use by a person."""
    try:
        token = submit_login(site, load_credentials(login))
    except LoginRejected as error:
        write_private(login.blocked_file, str(error))
        raise
    login.blocked_file.unlink(missing_ok=True)
    return token


def submit_login(site: Site, credentials: Credentials) -> str:
    response = httpx.post(
        site.api_url + LOGIN_PATH,
        headers={SESSION_HEADER: start_anonymous_session(site)},
        json={
            "custLogin": credentials.username,
            "custPassword": credentials.password,
            "persistent": False,
        },
        timeout=site.request_timeout_s,
    )
    try:
        body = response.json()
    except ValueError as error:
        raise ApiError(f"login: HTTP {response.status_code}, not JSON") from error
    if response.is_success and "sessionToken" in body:
        return body["sessionToken"]
    message = error_message(body, f"HTTP {response.status_code}")
    if response.is_client_error and response.status_code not in NOT_ABOUT_LOGIN:
        raise LoginRejected(f"the canteen rejected the login: {message}")
    raise ApiError(f"login: {message}")
