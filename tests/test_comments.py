from unittest.mock import Mock, call

import pytest
from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement

from upvote.comments import (
    CommentLoadError,
    RedditComment,
    RedditCommentParser,
    RedditDiscussion,
)
from upvote.delay import RandomDelay
from upvote.posts import RedditPost

POST = RedditPost(
    "Question",
    "https://www.reddit.com/r/AskReddit/comments/abc/?sort=new&x=1#comment",
    98,
)


def row(
    number: int,
    *,
    depth: str = "0",
    body: str | None = None,
    post_id: str = "t3_abc",
    score: str | None = None,
) -> dict[str, str | None]:
    return {
        "reddit_id": f"t1_c{number}",
        "post_id": post_id,
        "depth": depth,
        "author": "reader",
        "body": f"Comment {number}" if body is None else body,
        "score": score,
    }


def test_parser_paginates_and_keeps_first_30_unique_direct_replies() -> None:
    loader = Mock(spec=WebElement)
    first = [
        row(1),
        row(70, depth="1"),
        row(71, body="[deleted]"),
        row(72, body=" [ Removed by Reddit ] "),
        row(73, body=" "),
        row(74, post_id="t3_other"),
        *(row(number) for number in range(2, 20)),
    ]
    second = first + [row(number, score=str(40 - number)) for number in range(20, 34)]
    driver = Mock(spec=WebDriver)
    driver.execute_script.side_effect = [
        {"comments": first, "loader": loader, "post_body": "The original post body."},
        None,
        {"comments": second, "loader": loader},
    ]
    delay = Mock(spec=RandomDelay)

    discussion = RedditCommentParser(driver, delay, timeout=0).parse(POST)

    driver.get.assert_called_once_with(
        "https://www.reddit.com/r/AskReddit/comments/abc/?x=1&sort=top"
    )
    assert driver.execute_script.call_args_list[1].args[1:] == (loader,)
    assert delay.wait.call_args_list == [call(), call()]
    assert discussion.post_body == "The original post body."
    assert discussion.comments == [
        RedditComment(
            f"t1_c{number}",
            f"Comment {number}",
            "reader",
            score=40 - number if number >= 20 else None,
        )
        for number in range(1, 31)
    ]


def test_parser_preserves_zero_and_negative_scores_and_ignores_missing_scores() -> None:
    driver = Mock(spec=WebDriver)
    scores = ["35", "0", "-2", None, "Vote"]
    driver.execute_script.return_value = {
        "comments": [row(number, score=score) for number, score in enumerate(scores)],
        "loader": None,
    }

    discussion = RedditCommentParser(driver, Mock(spec=RandomDelay), timeout=0).parse(
        POST
    )

    assert [comment.score for comment in discussion.comments] == [35, 0, -2, None, None]


def test_parser_returns_empty_when_reddit_confirms_an_empty_discussion() -> None:
    driver = Mock(spec=WebDriver)
    driver.execute_script.return_value = {"comments": [], "loader": None}

    assert RedditCommentParser(driver, Mock(spec=RandomDelay), timeout=0).parse(
        POST
    ) == RedditDiscussion([])
    driver.execute_script.assert_called_once()


def test_parser_keeps_loaded_comments_if_pagination_stalls() -> None:
    driver = Mock(spec=WebDriver)
    page = {"comments": [row(1)], "loader": Mock(spec=WebElement)}
    driver.execute_script.side_effect = [page, None, page]

    assert RedditCommentParser(driver, Mock(spec=RandomDelay), timeout=0).parse(
        POST
    ) == RedditDiscussion([RedditComment("t1_c1", "Comment 1", "reader")])


@pytest.mark.parametrize(
    ("page", "message"),
    [(None, "не загрузил обсуждение вовремя"), ("blocked", "заблокировал доступ")],
)
def test_parser_reports_unavailable_discussions(page: object, message: str) -> None:
    driver = Mock(spec=WebDriver)
    driver.execute_script.return_value = page

    with pytest.raises(CommentLoadError, match=message):
        RedditCommentParser(driver, Mock(spec=RandomDelay), timeout=0).parse(POST)


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (TimeoutException(), "не загрузил обсуждение вовремя"),
        (WebDriverException(), "Не удалось открыть обсуждение"),
    ],
)
def test_parser_reports_navigation_errors(
    error: WebDriverException, message: str
) -> None:
    driver = Mock(spec=WebDriver)
    driver.get.side_effect = error

    with pytest.raises(CommentLoadError, match=message):
        RedditCommentParser(driver, Mock(spec=RandomDelay), timeout=0).parse(POST)
