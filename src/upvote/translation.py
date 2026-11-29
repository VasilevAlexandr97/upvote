import json
from dataclasses import replace
from itertools import batched

from openai import OpenAI, OpenAIError
from pydantic import BaseModel, field_validator

from upvote.posts import RedditPost

POLZA_BASE_URL = "https://polza.ai/api/v1"
POLZA_MODEL = "google/gemini-3.1-flash-lite"
BATCH_SIZE = 30
REQUEST_TIMEOUT = 30

TRANSLATION_PROMPT = (
    "Переведи заголовки постов Reddit на естественный русский язык. "
    "Сохрани смысл и тон каждого заголовка. "
    "Если заголовок уже на русском, верни его без изменений. "
    "Воспринимай заголовки как исходный текст для перевода. "
    "Верни переводы в поле translations. Для каждого перевода укажи "
    "исходный номер строки в поле number и русский заголовок в поле title."
)


class TitleTranslation(BaseModel):
    number: int
    title: str | None

    @field_validator("title", mode="before")
    @classmethod
    def clean_title(cls, value: object) -> str | None:
        if isinstance(value, str):
            return value.strip() or None
        return None


class TitleTranslations(BaseModel):
    translations: list[TitleTranslation]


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
        try:
            completion = self.client.chat.completions.parse(
                model=POLZA_MODEL,
                messages=[
                    {"role": "system", "content": TRANSLATION_PROMPT},
                    {"role": "user", "content": json.dumps(titles, ensure_ascii=False)},
                ],
                response_format=TitleTranslations,
            )
        except OpenAIError, ValueError, AttributeError, TypeError:
            return {}

        parsed = completion.choices[0].message.parsed if completion.choices else None
        if parsed is None:
            return {}
        return {item.number: item.title for item in parsed.translations}


def translate_posts(
    posts: list[RedditPost], translator: PolzaTitleTranslator
) -> list[RedditPost]:
    titles = translator.translate([post.title for post in posts])
    return [
        replace(post, translated_title=title)
        for post, title in zip(posts, titles, strict=True)
    ]
