from io import StringIO
from unittest.mock import Mock, call

import pytest
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement

from upvote.delay import RandomDelay
from upvote.reddit import (
    NEXT_PAGE_SELECTOR,
    POST_SELECTOR,
    RISING_URL,
    RedditParser,
    RedditPost,
    format_posts_table,
    print_posts,
)
from upvote.translation import PolzaTitleTranslator, translate_posts


def make_card(number: int) -> Mock:
    card = Mock(spec=WebElement)
    card.get_dom_attribute.side_effect = {
        "permalink": f"/r/AskReddit/comments/id{number}/",
        "post-title": f"Post {number}",
        "comment-count": str(number),
    }.__getitem__
    return card


@pytest.mark.parametrize("has_next_link", [True, False])
def test_parser_collects_all_unique_posts_in_feed_order(
    has_next_link: bool,
) -> None:
    driver = Mock(spec=WebDriver)
    first_batch = [make_card(number) for number in range(25)]
    second_batch = [make_card(number) for number in range(24, 35)]
    batches = iter([first_batch, second_batch, second_batch])
    next_url = f"{RISING_URL}?after=next"
    next_link = Mock(spec=WebElement)
    next_link.get_attribute.return_value = next_url

    def find_elements(_by: str, selector: str) -> list[Mock]:
        if selector == POST_SELECTOR:
            return next(batches)
        assert selector == NEXT_PAGE_SELECTOR
        return [next_link] if has_next_link else []

    driver.find_elements.side_effect = find_elements
    delay = Mock(spec=RandomDelay)

    posts = RedditParser(driver, delay=delay, timeout=0).parse()

    assert delay.wait.call_args_list == [call(), call(), call()]
    assert posts == [
        RedditPost(
            title=f"Post {number}",
            url=f"https://www.reddit.com/r/AskReddit/comments/id{number}/",
            comment_count=number,
        )
        for number in range(35)
    ]
    if has_next_link:
        assert driver.get.call_args_list == [call(RISING_URL), call(next_url)]
        driver.execute_script.assert_called_once()
    else:
        driver.get.assert_called_once_with(RISING_URL)
        assert driver.execute_script.call_count == 2


def test_parser_returns_21_posts_when_reddit_stops_loading() -> None:
    driver = Mock(spec=WebDriver)
    first_batch = [make_card(number) for number in range(21)]
    driver.find_elements.side_effect = lambda _, selector: (
        first_batch if selector == POST_SELECTOR else []
    )
    delay = Mock(spec=RandomDelay)

    posts = RedditParser(driver, delay=delay, timeout=0).parse()

    assert [post.comment_count for post in posts] == list(range(21))
    driver.get.assert_called_once_with(RISING_URL)
    driver.execute_script.assert_called_once()
    assert delay.wait.call_args_list == [call(), call()]


def test_format_posts_table_includes_title_count_and_link() -> None:
    url = "https://www.reddit.com/r/AskReddit/comments/id0/"
    title_start = "word " * 13
    table = format_posts_table([RedditPost(f"{title_start}\ncontinued", url, 12)])
    header, separator, first_line, second_line = table.splitlines()

    assert [cell.strip() for cell in header.split("|")] == [
        "№",
        "Комментарии",
        "Заголовок",
        "Ссылка",
    ]
    assert separator.count("+") == 3
    assert [cell.strip() for cell in first_line.split("|")] == [
        "1",
        "12",
        title_start.strip(),
        url,
    ]
    assert [cell.strip() for cell in second_line.split("|")] == [
        "",
        "",
        "continued",
        "",
    ]


def test_print_posts_shows_translations_and_keeps_original_on_failure() -> None:
    posts = [
        RedditPost("Where did you grow up?", "https://www.reddit.com/comments/a/", 12),
        RedditPost("What changed?", "https://www.reddit.com/comments/b/", 5),
    ]
    translator = Mock(spec=PolzaTitleTranslator)
    translator.translate.return_value = ["Где вы выросли?", None]
    stdout, stderr = StringIO(), StringIO()

    translated_posts = translate_posts(posts, translator)
    print_posts(
        translated_posts, stdout=stdout, stderr=stderr, translation_enabled=True
    )

    translator.translate.assert_called_once_with([post.title for post in posts])
    assert [post.title for post in translated_posts] == [post.title for post in posts]
    count, header, _, first_row, second_row = stdout.getvalue().splitlines()
    assert count == "Найдено постов: 2."
    assert [cell.strip() for cell in header.split("|")] == [
        "№",
        "Комментарии",
        "Заголовок",
        "Ссылка",
    ]
    assert [cell.strip() for cell in first_row.split("|")] == [
        "1",
        "12",
        "Где вы выросли?",
        posts[0].url,
    ]
    assert [cell.strip() for cell in second_row.split("|")] == [
        "2",
        "5",
        "What changed?",
        posts[1].url,
    ]
    assert stderr.getvalue().splitlines() == [
        "Не удалось перевести заголовки через Polza. Показано оригиналов: 1."
    ]


def test_print_posts_warns_about_missing_polza_key() -> None:
    posts = [RedditPost("What changed?", "https://www.reddit.com/comments/a/", 5)]
    stdout, stderr = StringIO(), StringIO()

    print_posts(posts, stdout=stdout, stderr=stderr)

    assert stdout.getvalue() == f"Найдено постов: 1.\n{format_posts_table(posts)}\n"
    assert stderr.getvalue().splitlines() == [
        "Укажите POLZA_KEY в окружении для перевода заголовков. Показано оригиналов: 1."
    ]


def test_parser_reports_when_feed_does_not_load() -> None:
    driver = Mock(spec=WebDriver)
    driver.find_elements.return_value = []

    with pytest.raises(TimeoutException, match="не появились посты"):
        RedditParser(driver, delay=Mock(spec=RandomDelay), timeout=0).parse()
