import json
from collections.abc import Callable
from threading import Event

import httpx2
import pytest
from openai import OpenAI

from upvote.comments import RedditComment
from upvote.translation import (
    BATCH_SIZE,
    COMMENT_BATCH_SIZE,
    POLZA_BASE_URL,
    REQUEST_TIMEOUT,
    PolzaCommentTranslator,
    PolzaTitleTranslator,
)


def make_client(send: Callable[[httpx2.Request], httpx2.Response]) -> OpenAI:
    return OpenAI(
        api_key="example-key",
        base_url=POLZA_BASE_URL,
        timeout=REQUEST_TIMEOUT,
        max_retries=0,
        http_client=httpx2.Client(transport=httpx2.MockTransport(send)),
    )


def completion(
    content: str | None, *, finish_reason: str = "stop", refusal: str | None = None
) -> httpx2.Response:
    return httpx2.Response(
        200,
        json={
            "id": "chatcmpl-test",
            "created": 1,
            "model": "google/gemini-3.1-flash-lite",
            "object": "chat.completion",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": finish_reason,
                    "message": {
                        "role": "assistant",
                        "content": content,
                        "refusal": refusal,
                    },
                }
            ],
        },
    )


def test_translation_matches_titles_by_row_number_using_structured_output() -> None:
    def send(request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == "https://polza.ai/api/v1/chat/completions"
        assert request.method == "POST"
        assert request.headers["Authorization"] == "Bearer example-key"

        payload = json.loads(request.content)
        assert payload["model"] == "google/gemini-3.1-flash-lite"
        response_format = payload["response_format"]
        assert response_format["type"] == "json_schema"
        assert response_format["json_schema"]["strict"] is True
        schema = response_format["json_schema"]["schema"]
        assert schema["required"] == ["translations"]
        assert schema["$defs"]["TitleTranslation"]["required"] == ["number", "title"]
        assert json.loads(payload["messages"][1]["content"]) == {
            "1": "Where did you grow up?",
            "2": "Что вас удивило?",
            "3": "What changed?",
            "4": "How did it start?",
            "5": "Which is your favorite?",
        }
        return completion(
            json.dumps(
                {
                    "translations": [
                        {"number": 4, "title": " "},
                        {"number": 2, "title": "Что вас удивило?"},
                        {"number": 1, "title": " Где вы выросли? "},
                        {"number": 5, "title": 42},
                    ]
                }
            )
        )

    titles = [
        "Where did you grow up?",
        "Что вас удивило?",
        "What changed?",
        "How did it start?",
        "Which is your favorite?",
    ]

    with make_client(send) as client:
        assert PolzaTitleTranslator(client).translate(titles) == [
            "Где вы выросли?",
            "Что вас удивило?",
            None,
            None,
            None,
        ]


@pytest.mark.parametrize(
    "first_result",
    [
        httpx2.Response(
            200, content=b"not JSON", headers={"Content-Type": "application/json"}
        ),
        httpx2.Response(200, json={"choices": []}),
        httpx2.Response(200, json={"choices": None}),
        completion("not JSON"),
        completion("[]"),
        completion(None, refusal="Перевод недоступен"),
        completion(None, finish_reason="content_filter"),
        httpx2.ReadTimeout("request timed out"),
        httpx2.Response(429, json={"error": {"message": "Too many requests"}}),
    ],
)
def test_translation_continues_after_batch_failure(
    first_result: httpx2.Response | httpx2.ReadTimeout,
) -> None:
    last_number = BATCH_SIZE + 1
    batches: list[dict[str, str]] = []

    def send(request: httpx2.Request) -> httpx2.Response:
        payload = json.loads(request.content)
        batches.append(json.loads(payload["messages"][1]["content"]))
        if len(batches) == 1:
            if isinstance(first_result, httpx2.ReadTimeout):
                raise first_result
            return first_result
        return completion(
            json.dumps({"translations": [{"number": last_number, "title": "Пост"}]})
        )

    titles = [f"Post {number}" for number in range(1, last_number + 1)]
    with make_client(send) as client:
        assert PolzaTitleTranslator(client).translate(titles) == [None] * BATCH_SIZE + [
            "Пост"
        ]

    assert batches == [
        {str(number): f"Post {number}" for number in range(1, last_number)},
        {str(last_number): f"Post {last_number}"},
    ]


def test_translation_skips_polza_without_titles() -> None:
    def send(_request: httpx2.Request) -> httpx2.Response:
        pytest.fail("No request should be sent for an empty list of titles")

    with make_client(send) as client:
        assert PolzaTitleTranslator(client).translate([]) == []


def test_comment_translation_keeps_order_and_continues_after_missing_and_failed_batches() -> (
    None
):
    batches: list[dict[str, str]] = []
    last_number = COMMENT_BATCH_SIZE * 2 + 1
    comments = [
        RedditComment(f"c{number}", f"Comment {number}", "reader", score=number)
        for number in range(1, last_number + 1)
    ]

    def send(request: httpx2.Request) -> httpx2.Response:
        payload = json.loads(request.content)
        batches.append(json.loads(payload["messages"][1]["content"]))
        schema = payload["response_format"]["json_schema"]["schema"]
        assert schema["$defs"]["CommentTranslation"]["required"] == ["number", "body"]
        if len(batches) == 1:
            return completion(
                json.dumps(
                    {
                        "translations": [
                            {"number": 2, "body": "Второй\n\nАбзац"},
                            {"number": 1, "body": " Первый "},
                            {"number": 3, "body": " "},
                        ]
                    }
                )
            )
        if len(batches) == 2:
            return httpx2.Response(
                429, json={"error": {"message": "Too many requests"}}
            )
        return completion(
            json.dumps({"translations": [{"number": last_number, "body": "Последний"}]})
        )

    with make_client(send) as client:
        result = PolzaCommentTranslator(client).translate(comments)

    assert batches == [
        {
            str(number): f"Comment {number}"
            for number in range(1, COMMENT_BATCH_SIZE + 1)
        },
        {
            str(number): f"Comment {number}"
            for number in range(COMMENT_BATCH_SIZE + 1, last_number)
        },
        {str(last_number): f"Comment {last_number}"},
    ]
    assert [comment.body for comment in result] == [
        comment.body for comment in comments
    ]
    assert [comment.author for comment in result] == ["reader"] * last_number
    assert [comment.score for comment in result] == list(range(1, last_number + 1))
    assert [comment.translated_body for comment in result] == [
        "Первый",
        "Второй\n\nАбзац",
        *([None] * (last_number - 3)),
        "Последний",
    ]


def test_comment_translation_stops_starting_batches_after_cancellation() -> None:
    cancelled = Event()
    comments = [
        RedditComment(f"c{number}", "Text") for number in range(COMMENT_BATCH_SIZE + 1)
    ]

    def send(_request: httpx2.Request) -> httpx2.Response:
        assert not cancelled.is_set()
        cancelled.set()
        return completion('{"translations": [{"number": 1, "body": "Текст"}]}')

    with make_client(send) as client:
        result = PolzaCommentTranslator(client).translate(comments, cancelled=cancelled)

    assert result[0].translated_body == "Текст"
    assert result[1:] == comments[1:]
