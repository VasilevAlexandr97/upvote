import json
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, call

import pytest
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.shadowroot import ShadowRoot
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from seleniumbase import BaseCase

from upvote.config import RedditConfig, load_config
from upvote.delay import RandomDelay
from upvote.reddit import (
    ACCOUNT_PROFILE,
    LOGIN_BUTTON,
    LOGIN_FIELD,
    PASSWORD_FIELD,
    RedditLogin,
)

SESSION = {"name": "reddit_session", "value": "example-session"}
CONFIG = RedditConfig(login="example-user", password="example-password")


def test_load_config_reads_credentials() -> None:
    config = load_config(
        {
            "REDDIT_LOGIN": " example-user ",
            "REDDIT_PASSWORD": " pass ",
            "POLZA_KEY": " example-key ",
            "SQLITE_PATH": "data/posts.sqlite3",
            "CHROMIUM_BINARY": "/usr/bin/chromium",
        }
    )

    assert config.reddit == RedditConfig(login="example-user", password=" pass ")
    assert config.polza.api_key == "example-key"
    assert config.database.path == Path("data/posts.sqlite3")
    assert config.chromium_binary == "/usr/bin/chromium"
    assert " pass " not in repr(config)
    assert "example-key" not in repr(config)


def test_load_config_requires_credentials() -> None:
    with pytest.raises(ValueError, match="REDDIT_LOGIN и REDDIT_PASSWORD"):
        load_config({"REDDIT_LOGIN": "example-user"})


def test_open_page_uses_uc_navigation_when_available() -> None:
    browser = Mock()

    RedditLogin(browser, delay=Mock(spec=RandomDelay))._open_page(
        "https://reddit.com/login"
    )

    browser.uc_open_with_reconnect.assert_called_once_with("https://reddit.com/login")
    browser.goto.assert_not_called()


def test_logged_in_state_uses_session_cookie() -> None:
    browser = Mock(spec=BaseCase)
    browser.get_cookie.return_value = SESSION

    assert RedditLogin(browser).is_logged_in()

    browser.is_element_present.assert_not_called()


def test_logged_in_state_finds_cookie_when_uc_mode_hides_it() -> None:
    browser = Mock(spec=BaseCase)
    browser.get_cookie.return_value = None
    browser.get_cookies.return_value = [SESSION]

    assert RedditLogin(browser).is_logged_in()

    browser.is_element_present.assert_not_called()


def test_logged_in_state_falls_back_to_account_menu() -> None:
    browser = Mock(spec=BaseCase)
    browser.get_cookie.return_value = None
    browser.get_cookies.return_value = []
    browser.is_element_present.return_value = True

    assert RedditLogin(browser).is_logged_in()
    browser.is_element_present.assert_called_once_with(ACCOUNT_PROFILE)


def test_anonymous_homepage_is_not_a_logged_in_state() -> None:
    browser = Mock(spec=BaseCase)
    browser.get_cookie.return_value = None
    browser.get_cookies.return_value = []
    browser.is_element_present.return_value = False

    assert not RedditLogin(browser).is_logged_in()


@pytest.mark.parametrize(
    ("shadow_dom", "landing_url", "session_cookies", "error"),
    [
        (True, "https://www.reddit.com/", [SESSION], None),
        (False, "https://reddit.com", [SESSION], None),
        (False, "https://www.reddit.com/r/AskReddit/rising/", [SESSION], None),
        (False, "https://reddit.com/login", [SESSION], "остался на /login"),
        (False, "https://reddit.com/login/?dest=%2F", [], "остался на /login"),
        (False, "https://www.reddit.com/", [], "не удалось подтвердить сессию"),
    ],
)
def test_login_saves_cookies_after_redirect_and_session_confirmation(
    tmp_path: Path,
    shadow_dom: bool,
    landing_url: str,
    session_cookies: list[dict[str, str]],
    error: str | None,
) -> None:
    browser = Mock(spec=BaseCase)
    browser.is_text_visible.return_value = False
    browser.get_cookie.return_value = None
    browser.get_cookies.return_value = []
    browser.is_element_present.return_value = False
    driver = Mock(spec=WebDriver, current_url="https://www.reddit.com/login/")
    browser.driver = driver
    username = Mock(spec=WebElement, **{"is_displayed.return_value": True})
    password = Mock(spec=WebElement, **{"is_displayed.return_value": True})
    fields = {
        (By.CSS_SELECTOR, LOGIN_FIELD): [username],
        (By.CSS_SELECTOR, PASSWORD_FIELD): [password],
    }
    if shadow_dom:
        root = Mock(spec=ShadowRoot)
        root.find_elements.side_effect = lambda *selector: fields[selector]
        host = Mock(spec=WebElement, shadow_root=root)
        driver.find_elements.side_effect = lambda _, selector: (
            [host] if selector == "faceplate-text-input" else []
        )
    else:
        driver.find_elements.side_effect = lambda *selector: fields.get(selector, [])
    delay = Mock(spec=RandomDelay)
    events: list[str] = []
    delay.wait.side_effect = lambda: events.append("delay")

    def goto(url: str) -> None:
        events.append(f"goto:{url}")

    def enter_login(login: str) -> None:
        events.append("login")

    def enter_password(password: str) -> None:
        events.append("password")

    def confirm_login(selector: str, *, timeout: float) -> None:
        events.append("click")
        username.send_keys.assert_called_once_with("example-user")
        password.send_keys.assert_called_once_with("example-password")
        driver.current_url = landing_url
        browser.get_cookies.return_value = session_cookies

    browser.goto.side_effect = goto
    username.send_keys.side_effect = enter_login
    password.send_keys.side_effect = enter_password
    browser.click.side_effect = confirm_login
    cookies_path = tmp_path / ".reddit-cookies.json"

    outcome = (
        nullcontext() if error is None else pytest.raises(TimeoutException, match=error)
    )
    with outcome:
        RedditLogin(browser, cookies_path, delay, timeout=0).login(CONFIG)

    assert browser.goto.call_args_list == [
        call.goto("https://www.reddit.com/r/AskReddit/rising"),
        call.goto("https://reddit.com/login"),
    ]
    assert events == [
        "goto:https://www.reddit.com/r/AskReddit/rising",
        "delay",
        "goto:https://reddit.com/login",
        "delay",
        "delay",
        "login",
        "delay",
        "password",
        "delay",
        "click",
    ]
    browser.click.assert_called_once_with(LOGIN_BUTTON, timeout=0)
    if error is None:
        assert json.loads(cookies_path.read_text()) == [SESSION]
    else:
        assert not cookies_path.exists()


@pytest.mark.parametrize("saved_session", ["existing cookies", json.dumps([SESSION])])
def test_login_leaves_cookie_file_untouched_if_form_is_missing(
    tmp_path: Path, saved_session: str
) -> None:
    browser = Mock(spec=BaseCase)
    browser.is_text_visible.return_value = True
    browser.is_element_present.return_value = False
    browser.driver = Mock(spec=WebDriver, current_url="https://www.reddit.com/")
    browser.driver.find_elements.return_value = []
    delay = Mock(spec=RandomDelay)
    cookies_path = tmp_path / ".reddit-cookies.json"
    cookies_path.write_text(saved_session)

    with pytest.raises(TimeoutException, match="Форма входа Reddit не появилась"):
        RedditLogin(browser, cookies_path, delay, timeout=0).login(CONFIG)

    assert delay.wait.call_count == 2
    browser.get_cookies.assert_not_called()
    browser.click.assert_not_called()
    assert browser.goto.call_args_list[-1] == call.goto("https://reddit.com/login")
    assert cookies_path.read_text() == saved_session
    if saved_session.startswith("["):
        browser.driver.add_cookie.assert_called_once_with(SESSION)
        browser.driver.delete_all_cookies.assert_called_once_with()


def test_login_restores_saved_session_without_credentials(tmp_path: Path) -> None:
    saved_cookie = {**SESSION, "domain": ".reddit.com", "expiry": 2_147_483_647}
    renewed_cookie = {**saved_cookie, "value": "renewed-session"}
    unrelated_cookie = {**SESSION, "domain": "example.org"}
    cookies_path = tmp_path / ".reddit-cookies.json"
    cookies_path.write_text(json.dumps([saved_cookie, unrelated_cookie]))
    browser = Mock(spec=BaseCase)
    browser.driver = Mock(spec=WebDriver, current_url="https://www.reddit.com/")
    browser.is_element_present.return_value = True
    browser.get_cookies.return_value = [renewed_cookie]

    config = load_config({}, require_reddit_credentials=False)
    RedditLogin(browser, cookies_path, Mock(spec=RandomDelay), timeout=0).login(
        config.reddit
    )

    browser.goto.assert_called_once_with("https://www.reddit.com/r/AskReddit/rising")
    assert browser.driver.mock_calls == [call.add_cookie(saved_cookie), call.refresh()]
    browser.is_element_present.assert_called_once_with(ACCOUNT_PROFILE)
    browser.click.assert_not_called()
    assert json.loads(cookies_path.read_text()) == [renewed_cookie]


def test_login_requires_credentials_when_session_is_missing(tmp_path: Path) -> None:
    browser = Mock(spec=BaseCase)
    browser.is_text_visible.return_value = False
    browser.get_cookie.return_value = None
    browser.get_cookies.return_value = []
    config = load_config({}, require_reddit_credentials=False)
    login = RedditLogin(
        browser, tmp_path / ".reddit-cookies.json", Mock(spec=RandomDelay)
    )

    with pytest.raises(ValueError, match="REDDIT_LOGIN и REDDIT_PASSWORD"):
        login.login(config.reddit)

    browser.goto.assert_called_once_with("https://www.reddit.com/r/AskReddit/rising")
    browser.click.assert_not_called()


def test_login_keeps_start_page_if_session_exists(tmp_path: Path) -> None:
    browser = Mock(spec=BaseCase)
    browser.is_text_visible.return_value = False
    browser.get_cookie.return_value = SESSION
    browser.get_cookies.return_value = [SESSION]
    delay = Mock(spec=RandomDelay)
    cookies_path = tmp_path / ".reddit-cookies.json"

    RedditLogin(browser, cookies_path, delay, timeout=0).login(CONFIG)

    browser.goto.assert_called_once_with("https://www.reddit.com/r/AskReddit/rising")
    delay.wait.assert_called_once_with()
    assert json.loads(cookies_path.read_text()) == [SESSION]
