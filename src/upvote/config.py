from collections.abc import Mapping
from dataclasses import dataclass, field
from os import environ
from pathlib import Path


@dataclass(frozen=True)
class RedditConfig:
    login: str = field(repr=False)
    password: str = field(repr=False)

    def validate_credentials(self) -> None:
        if not self.login or not self.password:
            raise ValueError("Укажите REDDIT_LOGIN и REDDIT_PASSWORD в окружении.")


@dataclass(frozen=True)
class PolzaConfig:
    api_key: str = field(repr=False)


@dataclass(frozen=True)
class DatabaseConfig:
    path: Path


@dataclass(frozen=True)
class Config:
    reddit: RedditConfig
    polza: PolzaConfig
    database: DatabaseConfig
    chromium_binary: str | None = None


def load_config(
    env: Mapping[str, str] = environ, *, require_reddit_credentials: bool = True
) -> Config:
    reddit = RedditConfig(
        login=env.get("REDDIT_LOGIN", "").strip(),
        password=env.get("REDDIT_PASSWORD", ""),
    )
    if require_reddit_credentials:
        reddit.validate_credentials()

    return Config(
        reddit=reddit,
        polza=PolzaConfig(api_key=env.get("POLZA_KEY", "").strip()),
        database=DatabaseConfig(path=Path(env.get("SQLITE_PATH") or "upvote.sqlite3")),
        chromium_binary=env.get("CHROMIUM_BINARY"),
    )
