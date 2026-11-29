import json
import sys
from argparse import ArgumentParser
from dataclasses import dataclass, replace
from os import environ
from pathlib import Path
from tempfile import NamedTemporaryFile
from textwrap import wrap
from typing import Literal, TextIO
from urllib.parse import urljoin, urlsplit

from openai import OpenAI
from selenium.common.exceptions import (
    DetachedShadowRootException,
    InvalidArgumentException,
    InvalidCookieDomainException,
    NoSuchShadowRootException,
    StaleElementReferenceException,
    TimeoutException,
    UnableToSetCookieException,
    WebDriverException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.shadowroot import ShadowRoot
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.wait import WebDriverWait
from seleniumbase import SB, BaseCase

from upvote.config import RedditConfig, load_config
from upvote.delay import RandomDelay
from upvote.translation import POLZA_BASE_URL, REQUEST_TIMEOUT, PolzaTitleTranslator

START_URL = "https://www.reddit.com/r/AskReddit/rising"
LOGIN_URL = "https://reddit.com/login"
NETWORK_BLOCK_TEXT = "You've been blocked by network security."
COOKIES_FILE = Path(".reddit-cookies.json")
SESSION_COOKIE = "reddit_session"
ACCOUNT_PROFILE = (
    "#user-drawer-avatar-logged-in, #user-drawer-content a[href^='/user/']"
)
LOGIN_BUTTON = "//button[normalize-space(.)='Log In' and not(@disabled)]"
REDDIT_HOSTS = {"reddit.com", "www.reddit.com"}
LOGIN_FIELD = 'input#login-username, input[autocomplete~="username"]'
PASSWORD_FIELD = (
    'input#login-password, input[type="password"]:not([autocomplete="new-password"])'
)

RISING_URL = "https://www.reddit.com/r/AskReddit/rising/"
POST_SELECTOR = 'shreddit-post[permalink*="/r/AskReddit/comments/" i]'
NEXT_PAGE_SELECTOR = 'a[href*="/r/AskReddit/rising/" i][href*="after="]'


class RedditLogin:
    def __init__(
        self,
        browser: BaseCase,
        cookies_path: Path = COOKIES_FILE,
        delay: RandomDelay | None = None,
        *,
        timeout: float = 15,
    ) -> None:
        self.browser = browser
        self.cookies_path = cookies_path
        self.delay = RandomDelay() if delay is None else delay
        self.timeout = timeout

    def login(self, config: RedditConfig | None = None) -> None:
        self._open_page(START_URL)
        if not self._restore_session() and (
            self.browser.is_text_visible(NETWORK_BLOCK_TEXT, "body")
            or not self._has_session_cookie()
        ):
            self._submit_form(config if config is not None else load_config().reddit)

        self._save_cookies()

    def is_logged_in(self) -> bool:
        if self._has_session_cookie():
            return True
        try:
            return self.browser.is_element_present(ACCOUNT_PROFILE)
        except WebDriverException:
            return False

    def _has_session_cookie(self) -> bool:
        return bool(self.browser.get_cookie(SESSION_COOKIE)) or any(
            cookie.get("name") == SESSION_COOKIE
            for cookie in self.browser.get_cookies()
        )

    def _open_page(self, url: str) -> None:
        uc_open = getattr(self.browser, "uc_open_with_reconnect", None)
        if uc_open is None:
            self.browser.goto(url)
        else:
            uc_open(url)
        self.delay.wait()

    def _submit_form(self, config: RedditConfig) -> None:
        self._open_page(LOGIN_URL)
        driver: WebDriver | None = self.browser.driver
        if driver is None:
            raise RuntimeError("Драйвер Chrome не запущен.")

        wait = WebDriverWait(
            driver,
            self.timeout,
            ignored_exceptions=(
                StaleElementReferenceException,
                DetachedShadowRootException,
            ),
        )
        username, password = wait.until(
            self._find_login_fields,
            "Форма входа Reddit не появилась. Проверьте, не показана ли CAPTCHA.",
        )
        self.delay.wait()
        username.send_keys(config.login)
        self.delay.wait()
        password.send_keys(config.password)
        self.delay.wait()
        self.browser.click(LOGIN_BUTTON, timeout=self.timeout)
        print("Форма входа отправлена.", flush=True)
        try:
            wait.until(self._login_confirmed)
        except TimeoutException:
            page = urlsplit(driver.current_url)
            if page.hostname in REDDIT_HOSTS and page.path.rstrip("/") == "/login":
                raise TimeoutException(
                    "После отправки формы Reddit остался на /login. "
                    "Проверьте данные аккаунта или запрос дополнительной проверки."
                ) from None
            raise TimeoutException(
                "После отправки формы не удалось подтвердить сессию Reddit."
            ) from None

    def _login_confirmed(self, driver: WebDriver) -> bool:
        page = urlsplit(driver.current_url)
        return (
            page.scheme == "https"
            and page.hostname in REDDIT_HOSTS
            and page.path.rstrip("/") != "/login"
            and self.is_logged_in()
        )

    @staticmethod
    def _find_login_fields(
        driver: WebDriver,
    ) -> tuple[WebElement, WebElement] | Literal[False]:
        page = urlsplit(driver.current_url)
        if page.scheme != "https" or page.hostname not in REDDIT_HOSTS:
            return False

        roots: list[WebDriver | ShadowRoot] = [driver]
        for host in driver.find_elements(By.CSS_SELECTOR, "faceplate-text-input"):
            try:
                roots.append(host.shadow_root)
            except NoSuchShadowRootException:
                continue

        username, password = (
            next(
                (
                    field
                    for root in roots
                    for field in root.find_elements(By.CSS_SELECTOR, selector)
                    if field.is_displayed()
                ),
                None,
            )
            for selector in (LOGIN_FIELD, PASSWORD_FIELD)
        )
        if username is None or password is None:
            return False
        return username, password

    def _restore_session(self) -> bool:
        try:
            cookies = json.loads(self.cookies_path.read_text(encoding="utf-8"))
        except OSError, ValueError:
            return False

        driver: WebDriver | None = self.browser.driver
        if driver is None or not isinstance(cookies, list):
            return False

        page = urlsplit(driver.current_url)
        if page.scheme != "https" or page.hostname not in REDDIT_HOSTS:
            return False

        added = False
        for cookie in cookies:
            if (
                not isinstance(cookie, dict)
                or not isinstance(cookie.get("name"), str)
                or not isinstance(cookie.get("value"), str)
            ):
                continue
            domain = cookie.get("domain", page.hostname)
            if not isinstance(domain, str) or domain.lstrip(".").lower() not in {
                "reddit.com",
                page.hostname,
            }:
                continue
            try:
                driver.add_cookie(cookie)
            except (
                InvalidArgumentException,
                InvalidCookieDomainException,
                UnableToSetCookieException,
            ):
                continue
            added = True

        if not added:
            return False

        driver.refresh()
        try:
            WebDriverWait(driver, self.timeout).until(
                lambda _: self.browser.is_element_present(ACCOUNT_PROFILE)
            )
        except TimeoutException:
            driver.delete_all_cookies()
            return False
        return True

    def _save_cookies(self) -> None:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=self.cookies_path.parent,
            prefix=".reddit-cookies-",
            suffix=".tmp",
            delete_on_close=False,
        ) as temporary_file:
            json.dump(self.browser.get_cookies(), temporary_file, indent=2)
            temporary_file.close()
            Path(temporary_file.name).replace(self.cookies_path)


@dataclass(frozen=True)
class RedditPost:
    title: str
    url: str
    comment_count: int


class RedditParser:
    def __init__(
        self,
        driver: WebDriver,
        delay: RandomDelay | None = None,
        *,
        timeout: float = 10,
    ) -> None:
        self.driver = driver
        self.delay = RandomDelay() if delay is None else delay
        self.timeout = timeout

    def parse(self) -> list[RedditPost]:
        driver = self.driver
        driver.get(RISING_URL)
        self.delay.wait()
        wait = WebDriverWait(driver, self.timeout)
        cards = wait.until(
            lambda page: page.find_elements(By.CSS_SELECTOR, POST_SELECTOR),
            "В ленте r/AskReddit Rising не появились посты.",
        )
        posts: dict[str, RedditPost] = {}
        visited_pages = {RISING_URL}
        while True:
            for card in cards:
                url = urljoin(RISING_URL, card.get_dom_attribute("permalink"))
                if url in posts:
                    continue
                title = card.get_dom_attribute("post-title")
                count = card.get_dom_attribute("comment-count")
                if not title or count is None or not count.isdecimal():
                    raise ValueError(
                        f"Не удалось прочитать заголовок или число комментариев: {url}"
                    )
                posts[url] = RedditPost(title, url, int(count))

            next_links = driver.find_elements(By.CSS_SELECTOR, NEXT_PAGE_SELECTOR)
            next_url = next_links[0].get_attribute("href") if next_links else None
            if next_url and next_url not in visited_pages:
                visited_pages.add(next_url)
                driver.get(next_url)
            else:
                driver.execute_script(
                    "const loader = document.querySelector('faceplate-partial[slot=load-after]');"
                    "if (loader) loader.scrollIntoView();"
                    "else window.scrollTo(0, document.body.scrollHeight);"
                )

            self.delay.wait()

            try:
                cards = wait.until(lambda page: self._new_cards(page, posts))
            except TimeoutException:
                return list(posts.values())

    @staticmethod
    def _new_cards(driver: WebDriver, posts: dict[str, RedditPost]) -> list[WebElement]:
        return [
            card
            for card in driver.find_elements(By.CSS_SELECTOR, POST_SELECTOR)
            if urljoin(RISING_URL, card.get_dom_attribute("permalink")) not in posts
        ]


def format_posts_table(posts: list[RedditPost]) -> str:
    rows = [("№", "Комментарии", "Заголовок", "Ссылка")]
    for number, post in enumerate(posts, start=1):
        title = " ".join(post.title.split())
        first_line, *remaining_lines = wrap(title, width=64) or [""]
        rows.append((str(number), str(post.comment_count), first_line, post.url))
        rows.extend(("", "", line, "") for line in remaining_lines)

    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    number_width, count_width, title_width, _ = widths
    lines = [
        f"{number:>{number_width}} | {count:>{count_width}} | {title:<{title_width}} | {url}".rstrip()
        for number, count, title, url in rows
    ]
    lines.insert(1, "-+-".join("-" * width for width in widths))
    return "\n".join(lines)


def print_posts(
    posts: list[RedditPost],
    *,
    stdout: TextIO,
    stderr: TextIO,
    translator: PolzaTitleTranslator | None = None,
) -> None:
    print(f"Найдено постов: {len(posts)}.", file=stdout, flush=True)
    titles = (
        translator.translate([post.title for post in posts])
        if translator is not None
        else [None] * len(posts)
    )
    if missing := titles.count(None):
        warning = (
            "Не удалось перевести заголовки через Polza."
            if translator is not None
            else "Укажите POLZA_KEY в окружении для перевода заголовков."
        )
        print(f"{warning} Показано оригиналов: {missing}.", file=stderr)

    table_posts = [
        replace(post, title=title) if title is not None else post
        for post, title in zip(posts, titles, strict=True)
    ]
    print(format_posts_table(table_posts), file=stdout)


def main() -> None:
    parser = ArgumentParser(description="Вход в Reddit и сбор постов AskReddit Rising.")
    parser.add_argument(
        "--headed",
        action="store_true",
        help="показать Chrome для ручного подтверждения входа",
    )
    args = parser.parse_args()
    use_xvfb = sys.platform == "linux" and not args.headed
    display_variables = ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET")
    desktop_environment = (
        {name: environ.pop(name) for name in display_variables if name in environ}
        if use_xvfb
        else {}
    )
    try:
        with SB(
            uc=True,
            headed=args.headed,
            headless=not (args.headed or use_xvfb),
            xvfb=use_xvfb,
            chromium_arg="ozone-platform=x11" if use_xvfb else None,
            binary_location=environ.get("CHROMIUM_BINARY"),
            locale_code="en-US",
            page_load_strategy="eager",
        ) as browser:
            display = environ.get("DISPLAY")
            if use_xvfb and (
                not display or display == desktop_environment.get("DISPLAY")
            ):
                raise SystemExit("Не удалось запустить отдельный дисплей Xvfb.")
            RedditLogin(browser, timeout=120 if args.headed else 30).login()
            print(f"Cookies сохранены в {COOKIES_FILE}.")
            driver: WebDriver | None = browser.driver
            if driver is None:
                raise RuntimeError("Драйвер Chrome не запущен.")
            posts = RedditParser(driver).parse()
    except ValueError as error:
        raise SystemExit(str(error)) from None
    except TimeoutException as error:
        raise SystemExit(error.msg) from None
    finally:
        if use_xvfb:
            for name in display_variables:
                environ.pop(name, None)
            environ.update(desktop_environment)

    api_key = environ.get("POLZA_KEY", "").strip()
    if not api_key:
        print_posts(posts, stdout=sys.stdout, stderr=sys.stderr)
        return

    with OpenAI(
        api_key=api_key, base_url=POLZA_BASE_URL, timeout=REQUEST_TIMEOUT, max_retries=0
    ) as client:
        print_posts(
            posts,
            stdout=sys.stdout,
            stderr=sys.stderr,
            translator=PolzaTitleTranslator(client),
        )


if __name__ == "__main__":
    main()
