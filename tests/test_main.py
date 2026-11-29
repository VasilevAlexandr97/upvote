from contextlib import closing
from unittest.mock import Mock

from dishka import make_container
from openai import OpenAI
from selenium.webdriver.remote.webdriver import WebDriver
from seleniumbase import BaseCase

from upvote.config import Config, load_config
from upvote.main import UpvoteProvider
from upvote.reddit import RedditLogin, RedditParser
from upvote.translation import PolzaTitleTranslator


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

    assert login.browser is browser
    assert parser.driver is driver
    assert login.delay is parser.delay
    assert login.timeout == 30


def test_dishka_closes_polza_client_with_app_container() -> None:
    config = load_config({"POLZA_KEY": "test-key"}, require_reddit_credentials=False)

    with closing(
        make_container(UpvoteProvider(), context={Config: config})
    ) as container:
        translator = container.get(PolzaTitleTranslator)
        client = container.get(OpenAI)
        assert translator.client is client
        assert not client.is_closed()

    assert client.is_closed()
