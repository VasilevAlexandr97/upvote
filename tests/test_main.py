from contextlib import closing
from io import StringIO
from unittest.mock import Mock

import pytest
from dishka import make_container
from openai import OpenAI
from selenium.webdriver.remote.webdriver import WebDriver
from seleniumbase import BaseCase

from upvote.comments import RedditCommentParser
from upvote.config import Config, load_config
from upvote.main import UpvoteProvider, present_posts
from upvote.posts import RedditPost
from upvote.reddit import RedditLogin, RedditParser
from upvote.translation import PolzaCommentTranslator, PolzaTitleTranslator


class Terminal(StringIO):
    def isatty(self) -> bool:
        return True


def test_dishka_wires_reddit_services_to_the_same_browser() -> None:
    driver = Mock(spec=WebDriver)
    browser = Mock(spec=BaseCase, driver=driver)
    config = load_config({}, require_reddit_credentials=False)

    with (
        closing(
            make_container(UpvoteProvider(), context={Config: config})
        ) as container,
        container(context={BaseCase: browser}) as reddit,
    ):
        login = reddit.get(RedditLogin)
        parser = reddit.get(RedditParser)
        comment_parser = reddit.get(RedditCommentParser)

    assert login.browser is browser
    assert parser.driver is driver
    assert login.delay is parser.delay
    assert comment_parser.driver is driver
    assert comment_parser.delay is parser.delay
    assert login.timeout == 30


def test_dishka_closes_polza_client_with_app_container() -> None:
    config = load_config({"POLZA_KEY": "test-key"}, require_reddit_credentials=False)

    with closing(
        make_container(UpvoteProvider(), context={Config: config})
    ) as container:
        translator = container.get(PolzaTitleTranslator)
        comment_translator = container.get(PolzaCommentTranslator)
        client = container.get(OpenAI)
        assert translator.client is client
        assert comment_translator.client is client
        assert not client.is_closed()

    assert client.is_closed()


@pytest.mark.parametrize(
    ("stdin", "stdout"), [(Terminal, StringIO), (StringIO, Terminal)]
)
def test_redirected_terminal_prints_table_without_opening_tui(
    stdin: type[StringIO], stdout: type[StringIO]
) -> None:
    output = stdout()
    show_tui = Mock()
    present_posts(
        [RedditPost("Original question", "https://www.reddit.com/comments/a/", 1)],
        stdin=stdin(),
        stdout=output,
        stderr=StringIO(),
        translation_enabled=False,
        show_tui=show_tui,
    )

    show_tui.assert_not_called()
    assert "Original question" in output.getvalue()


def test_interactive_terminal_opens_tui() -> None:
    stdout = Terminal()
    show_tui = Mock()
    present_posts(
        [],
        stdin=Terminal(),
        stdout=stdout,
        stderr=StringIO(),
        translation_enabled=False,
        show_tui=show_tui,
    )

    show_tui.assert_called_once_with()
    assert stdout.getvalue() == ""
