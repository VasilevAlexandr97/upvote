import json
from dataclasses import replace
from itertools import batched
from threading import Event

from openai import OpenAI, OpenAIError
from pydantic import BaseModel, field_validator

from upvote.comments import RedditComment
from upvote.posts import RedditPost

POLZA_BASE_URL = "https://polza.ai/api/v1"
POLZA_MODEL = "google/gemini-3.1-flash-lite"
BATCH_SIZE = 30
COMMENT_BATCH_SIZE = 5
REQUEST_TIMEOUT = 30

TRANSLATION_PROMPT = (
    "Переведи заголовки постов Reddit на естественный русский язык. "
    "Сохрани смысл и тон каждого заголовка. "
    "Если заголовок уже на русском, верни его без изменений. "
    "Воспринимай заголовки как исходный текст для перевода. "
    "Верни переводы в поле translations. Для каждого перевода укажи "
    "исходный номер строки в поле number и русский заголовок в поле title."
)
COMMENT_TRANSLATION_PROMPT = (
    "Переведи тексты постов и комментариев Reddit на естественный русский язык. "
    "Сохрани смысл, тон и абзацы, ничего не сокращай. Если текст уже на русском, "
    "верни его без изменений. Воспринимай записи как исходный текст "
    "для перевода. Верни переводы в поле translations. "
    "Для каждого перевода укажи исходный номер в поле number "
    "и переведённый текст в поле body."
)


def _clean_translation(value: object) -> str | None:
    if isinstance(value, str):
        return value.strip() or None
    return None


class TitleTranslation(BaseModel):
    number: int
    title: str | None

    @field_validator("title", mode="before")
    @classmethod
    def clean_title(cls, value: object) -> str | None:
        return _clean_translation(value)


class TitleTranslations(BaseModel):
    translations: list[TitleTranslation]


class CommentTranslation(BaseModel):
    number: int
    body: str | None

    @field_validator("body", mode="before")
    @classmethod
    def clean_body(cls, value: object) -> str | None:
        return _clean_translation(value)


class CommentTranslations(BaseModel):
    translations: list[CommentTranslation]


def _request_translations[Result: BaseModel](
    client: OpenAI,
    prompt: str,
    texts: dict[int, str],
    response_format: type[Result],
) -> Result | None:
    try:
        completion = client.chat.completions.parse(
            model=POLZA_MODEL,
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(texts, ensure_ascii=False)},
            ],
            response_format=response_format,
        )
    except OpenAIError, ValueError, AttributeError, TypeError:
        return None
    return completion.choices[0].message.parsed if completion.choices else None


class PolzaTitleTranslator:
    def __init__(self, client: OpenAI) -> None:
        self.client = client

    def translate(self, titles: list[str]) -> list[str | None]:
        results: list[str | None] = []
        for batch in batched(enumerate(titles, start=1), BATCH_SIZE):
            translations = self._translate_batch(dict(batch))
            results.extend(translations.get(number) for number, _ in batch)
        return results

    def _translate_batch(self, titles: dict[int, str]) -> dict[int, str | None]:
        parsed = _request_translations(
            self.client, TRANSLATION_PROMPT, titles, TitleTranslations
        )
        if parsed is None:
            return {}
        return {item.number: item.title for item in parsed.translations}


class PolzaCommentTranslator:
    def __init__(self, client: OpenAI) -> None:
        self.client = client

    def translate_post_body(self, body: str) -> str | None:
        return self._translate_batch({1: body}).get(1)

    def translate(
        self, comments: list[RedditComment], *, cancelled: Event | None = None
    ) -> list[RedditComment]:
        result: list[RedditComment] = []
        for batch in batched(enumerate(comments, start=1), COMMENT_BATCH_SIZE):
            if cancelled is not None and cancelled.is_set():
                return result + comments[len(result) :]
            translations = self._translate_batch(
                {number: comment.body for number, comment in batch}
            )
            result.extend(
                replace(comment, translated_body=translations.get(number))
                for number, comment in batch
            )
        return result

    def _translate_batch(self, texts: dict[int, str]) -> dict[int, str | None]:
        parsed = _request_translations(
            self.client, COMMENT_TRANSLATION_PROMPT, texts, CommentTranslations
        )
        return (
            {item.number: item.body for item in parsed.translations}
            if parsed is not None
            else {}
        )


def translate_posts(
    posts: list[RedditPost], translator: PolzaTitleTranslator
) -> list[RedditPost]:
    titles = translator.translate([post.title for post in posts])
    return [
        replace(post, translated_title=title)
        for post, title in zip(posts, titles, strict=True)
    ]
