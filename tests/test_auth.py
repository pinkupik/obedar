from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from obedar import auth
from obedar.api import ApiError
from obedar.auth import Credentials, LoginRejected, LoginRequired, load_credentials
from obedar.config import load_config

TEMPLATE = Path(__file__).parent.parent / "src/obedar/templates/config.toml"
SITE = load_config(TEMPLATE).site


@pytest.fixture
def login(tmp_path, monkeypatch):
    monkeypatch.delenv(auth.CREDENTIALS_DIRECTORY, raising=False)
    login = replace(
        load_config(TEMPLATE).login,
        login_file=tmp_path / "septim-login",
        blocked_file=tmp_path / "login-blocked",
    )
    login.login_file.write_text(Credentials("me", "se cret").serialize())
    return login


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr(auth, "start_anonymous_session", lambda _site: "anonymous")
    server = {"status": 200, "body": {"sessionToken": "t"}, "requests": []}

    def post(url, **kwargs):
        server["requests"].append((url, kwargs))
        return httpx.Response(server["status"], json=server["body"])

    monkeypatch.setattr(auth.httpx, "post", post)
    return server


def test_logs_in(login, server):
    assert auth.log_in(SITE, login) == "t"
    url, kwargs = server["requests"][0]
    assert url == SITE.api_url + auth.LOGIN_PATH
    assert kwargs["json"] == {"custLogin": "me", "custPassword": "se cret", "persistent": False}


def test_rejected_login_is_tried_once_until_a_person_retries(login, server):
    server |= {"status": 400, "body": {"error": {"message": "wrong"}}}
    for _ in range(3):
        with pytest.raises(LoginRequired):
            auth.log_in(SITE, login)
    assert len(server["requests"]) == 1
    server |= {"status": 200, "body": {"sessionToken": "t"}}
    assert auth.retry_login(SITE, login) == "t"
    assert auth.log_in(SITE, login) == "t"


@pytest.mark.parametrize("status", [429, 500, 503])
def test_server_trouble_does_not_block(login, server, status):
    server |= {"status": status, "body": {"error": {"message": "busy"}}}
    with pytest.raises(ApiError):
        auth.log_in(SITE, login)
    assert not login.blocked_file.exists()


def test_missing_login_does_not_block(login, server):
    login.login_file.unlink()
    with pytest.raises(LoginRequired) as error:
        auth.log_in(SITE, login)
    assert not isinstance(error.value, LoginRejected)
    assert not login.blocked_file.exists()


def test_systemd_credential_wins(login, tmp_path, monkeypatch):
    (tmp_path / "creds").mkdir()
    (tmp_path / "creds" / auth.CREDENTIAL_NAME).write_text("other\npw")
    monkeypatch.setenv(auth.CREDENTIALS_DIRECTORY, str(tmp_path / "creds"))
    assert load_credentials(login) == Credentials("other", "pw")


def test_password_is_hidden_from_logs(login):
    assert "se cret" not in repr(load_credentials(login))
