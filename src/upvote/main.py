import sys
from argparse import ArgumentParser
from collections.abc import Callable, Generator, Iterator
from contextlib import closing, contextmanager
from os import environ
from typing import TextIO

from dishka import Provider, Scope, from_context, make_container, provide
from openai import OpenAI
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.remote.webdriver import WebDriver
from seleniumbase import SB, BaseCase
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from upvote.comments import RedditCommentParser
from upvote.config import Config, load_config
from upvote.database import create_database_engine
from upvote.delay import RandomDelay
from upvote.posts import RedditPost, save_posts
from upvote.reddit import COOKIES_FILE, RedditLogin, RedditParser, print_posts
from upvote.translation import (
    POLZA_BASE_URL,
    REQUEST_TIMEOUT,
    PolzaCommentTranslator,
    PolzaTitleTranslator,
    translate_posts,
)
from upvote.tui import run_tui
from upvote.video.export import VideoExporter
from upvote.video.ffmpeg import FFmpeg
from upvote.video.speech import PolzaSpeech


class UpvoteProvider(Provider):
    scope = Scope.APP

    config = from_context(provides=Config)
    browser = from_context(provides=BaseCase, scope=Scope.REQUEST)
    translator = provide(PolzaTitleTranslator)
    comment_translator = provide(PolzaCommentTranslator)
    speech = provide(PolzaSpeech)

    @provide
    def video_exporter(
        self,
        config: Config,
        translator: PolzaTitleTranslator,
        comment_translator: PolzaCommentTranslator,
        speech: PolzaSpeech,
    ) -> VideoExporter:
        return VideoExporter(
            config.video, translator, comment_translator, speech, FFmpeg()
        )

    @provide(scope=Scope.REQUEST)
    def delay(self) -> RandomDelay:
        return RandomDelay()

    @provide(scope=Scope.REQUEST)
    def reddit_login(self, browser: BaseCase, delay: RandomDelay) -> RedditLogin:
        return RedditLogin(browser, delay=delay, timeout=30)

    @provide(scope=Scope.REQUEST)
    def driver(self, browser: BaseCase) -> WebDriver:
        driver: WebDriver | None = browser.driver
        if driver is None:
            raise RuntimeError("Драйвер Chrome не запущен.")
        return driver

    @provide(scope=Scope.REQUEST)
    def reddit_parser(self, driver: WebDriver, delay: RandomDelay) -> RedditParser:
        return RedditParser(driver, delay=delay)

    @provide(scope=Scope.REQUEST)
    def reddit_comment_parser(
        self, driver: WebDriver, delay: RandomDelay
    ) -> RedditCommentParser:
        return RedditCommentParser(driver, delay=delay)

    @provide
    def database_engine(self, config: Config) -> Iterator[Engine]:
        engine = create_database_engine(config.database)
        try:
            yield engine
        finally:
            engine.dispose()

    @provide
    def polza_client(self, config: Config) -> Iterator[OpenAI]:
        with OpenAI(
            api_key=config.polza.api_key,
            base_url=POLZA_BASE_URL,
            timeout=REQUEST_TIMEOUT,
            max_retries=0,
        ) as client:
            yield client


@contextmanager
def open_browser(chromium_binary: str | None) -> Generator[BaseCase]:
    use_xvfb = sys.platform == "linux"
    display_variables = ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET")
    desktop_environment = (
        {name: environ.pop(name) for name in display_variables if name in environ}
        if use_xvfb
        else {}
    )
    try:
        with SB(
            uc=True,
            headed=False,
            headless=not use_xvfb,
            xvfb=use_xvfb,
            chromium_arg="ozone-platform=x11" if use_xvfb else None,
            binary_location=chromium_binary,
            locale_code="en-US",
            page_load_strategy="eager",
        ) as browser:
            display = environ.get("DISPLAY")
            if use_xvfb and (
                not display or display == desktop_environment.get("DISPLAY")
            ):
                raise SystemExit("Не удалось запустить отдельный дисплей Xvfb.")
            yield browser
    finally:
        if use_xvfb:
            for name in display_variables:
                environ.pop(name, None)
            environ.update(desktop_environment)


def present_posts(
    posts: list[RedditPost],
    *,
    stdin: TextIO,
    stdout: TextIO,
    stderr: TextIO,
    translation_enabled: bool,
    show_tui: Callable[[], None],
) -> None:
    if stdin.isatty() and stdout.isatty():
        show_tui()
    else:
        print_posts(
            posts, stdout=stdout, stderr=stderr, translation_enabled=translation_enabled
        )


def main() -> None:
    ArgumentParser(
        description="Сбор постов AskReddit Rising, просмотр обсуждений и экспорт видео."
    ).parse_args()
    config = load_config(require_reddit_credentials=False)
    translation_enabled = bool(config.polza.api_key)

    with closing(
        make_container(UpvoteProvider(), context={Config: config})
    ) as container:
        try:
            with (
                open_browser(config.chromium_binary) as browser,
                container(context={BaseCase: browser}) as reddit,
            ):
                reddit.get(RedditLogin).login(config.reddit)
                print(f"Cookies сохранены в {COOKIES_FILE}.")
                posts = reddit.get(RedditParser).parse()
                if translation_enabled:
                    posts = translate_posts(posts, container.get(PolzaTitleTranslator))
                save_posts(posts, container.get(Engine))

                def show_tui() -> None:
                    run_tui(
                        posts,
                        reddit.get(RedditCommentParser),
                        container.get(PolzaCommentTranslator)
                        if translation_enabled
                        else None,
                        video=config.video,
                        export=container.get(VideoExporter).export
                        if translation_enabled
                        else None,
                    )

                present_posts(
                    posts,
                    stdin=sys.stdin,
                    stdout=sys.stdout,
                    stderr=sys.stderr,
                    translation_enabled=translation_enabled,
                    show_tui=show_tui,
                )
        except ValueError as error:
            raise SystemExit(str(error)) from None
        except TimeoutException as error:
            raise SystemExit(error.msg) from None
        except SQLAlchemyError as error:
            raise SystemExit(
                f"Не удалось сохранить посты в {config.database.path}: {error}"
            ) from None


if __name__ == "__main__":
    main()
