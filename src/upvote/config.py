from collections.abc import Mapping
from dataclasses import dataclass, field
from os import environ


@dataclass(frozen=True)
class RedditConfig:
    login: str = field(repr=False)
    password: str = field(repr=False)


@dataclass(frozen=True)
class Config:
    reddit: RedditConfig


def load_config(env: Mapping[str, str] = environ) -> Config:
    login = env.get("REDDIT_LOGIN", "").strip()
    password = env.get("REDDIT_PASSWORD", "")
    if not login or not password:
        raise ValueError("Укажите REDDIT_LOGIN и REDDIT_PASSWORD в окружении.")

    return Config(reddit=RedditConfig(login=login, password=password))
