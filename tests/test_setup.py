import httpx
import pytest

from obedar import setup
from obedar.config import load_config
from obedar.discord_api import Application, Channel

LOCAL, REMOTE = "http://localhost:11434/v1", "https://llm.example/v1"
LOGIN, KEY, TOKEN = "pass word", "llm-key-1", "token-1"


class FakeDiscord:
    visible = True

    def __init__(self, _token):
        pass

    def application(self):
        return Application("9", 111, "me", public=True)

    def text_channels(self):
        return [Channel(222, "Home / #general"), Channel(333, "Home / #obedar")]

    def can_see(self, _channel):
        return self.visible


class FakeCanteen:
    def __init__(self, *_args):
        pass

    def canteen_names(self):
        return ["Menza Albertov", "Menza Troja"]


@pytest.fixture
def wizard(tmp_path, monkeypatch):
    config_file = tmp_path / "obedar" / "config.toml"
    template = setup._template("config.toml").replace("~/.local/state/obedar", str(tmp_path))
    real_template = setup._template
    monkeypatch.setattr(
        setup, "_template", lambda name: template if name == "config.toml" else real_template(name)
    )
    monkeypatch.setattr(setup, "DiscordApi", FakeDiscord)
    monkeypatch.setattr(setup, "CanteenApi", FakeCanteen)
    monkeypatch.setattr(setup, "start_anonymous_session", lambda _site: "t")
    monkeypatch.setattr(setup, "submit_login", lambda *_args: "t")
    monkeypatch.setattr(setup, "_models", lambda *_args: ["other", "gemma4:e4b"])
    monkeypatch.setattr(FakeDiscord, "visible", True)

    def run(inputs, secrets):
        given, hidden = iter(inputs), iter(secrets)
        monkeypatch.setattr("builtins.input", lambda _prompt: next(given))
        monkeypatch.setattr(setup, "getpass", lambda _prompt: next(hidden))
        code = setup.run_setup(config_file)
        assert next(given, None) is None and next(hidden, None) is None
        return code, load_config(config_file)

    return run


# login name, API address, invited, channel 2, then Monday to Friday
FIRST = ["me", REMOTE, "", "2", "2", "", "1", "", ""]


def test_first_run_writes_a_complete_private_config(wizard, tmp_path):
    code, config = wizard(FIRST, [LOGIN, KEY, TOKEN])
    assert code == 0
    assert (config.discord.owner_id, config.discord.channel_id) == (111, 333)
    assert [(d.weekday, d.canteen) for d in config.days] == [
        ("monday", "Menza Troja"),
        ("wednesday", "Menza Albertov"),
    ]
    assert config.login.login_file.read_text() == f"me\n{LOGIN}"
    assert config.llm.key_file.read_text() == KEY
    assert config.ordering.auto_order is False
    assert all(f.stat().st_mode & 0o077 == 0 for f in (tmp_path / "obedar").iterdir())


def test_second_run_keeps_everything(wizard):
    _, before = wizard(FIRST, [LOGIN, KEY, TOKEN])
    code, after = wizard(["", ""], ["", ""])
    assert (code, after) == (0, before)


def test_other_provider_changes_only_the_llm_address(wizard):
    _, before = wizard(FIRST, [LOGIN, KEY, TOKEN])
    _, after = wizard(["", LOCAL + "/"], [""])
    assert after.llm.base_url == LOCAL
    assert after.site == before.site


def test_saved_key_is_never_used_for_another_provider(wizard):
    wizard(FIRST, [LOGIN, KEY, TOKEN])
    code, config = wizard(["", "http://elsewhere/v1"], ["", ""])
    assert code == 0
    assert config.llm.base_url == REMOTE
    assert config.llm.key_file.read_text() == KEY


def test_unknown_model_is_chosen_from_the_list(wizard, monkeypatch):
    monkeypatch.setattr(setup, "_models", lambda *_args: ["a", "b"])
    _, config = wizard(["me", REMOTE, "2", "", "2", "", "", "", "", ""], [LOGIN, KEY, TOKEN])
    assert config.llm.model == "b"


def test_what_fails_its_check_is_not_saved(wizard, monkeypatch):
    def reject(*_args):
        raise ValueError("wrong password")

    monkeypatch.setattr(setup, "submit_login", reject)
    monkeypatch.setattr(FakeDiscord, "visible", False)
    code, config = wizard(FIRST, [LOGIN, KEY, TOKEN])
    assert code == 1
    assert not config.login.login_file.exists()
    assert not config.discord.token_file.exists()


def test_local_model_needs_no_key(wizard):
    code, config = wizard(["me", "", "", "2", "2", "", "", "", ""], [LOGIN, TOKEN])
    assert code == 0
    assert (config.llm.base_url, config.llm.model) == (LOCAL, "gemma4:e4b")


def test_server_without_models_is_explained(monkeypatch):
    request = httpx.Request("GET", LOCAL)
    monkeypatch.setattr(
        setup.httpx,
        "get",
        lambda *_args, **_kwargs: httpx.Response(200, json={"data": []}, request=request),
    )
    with pytest.raises(ValueError, match="ollama pull"):
        setup._models(LOCAL, "none")
