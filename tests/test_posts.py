import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import Engine, select

from upvote.config import DatabaseConfig
from upvote.database import create_database_engine
from upvote.posts import Post, RedditPost, save_posts


def upgrade_test_database(engine: Engine, revision: str = "head") -> None:
    config = AlembicConfig(
        toml_file=Path(__file__).resolve().parents[1] / "pyproject.toml",
        attributes={"engine": engine},
    )
    command.upgrade(config, revision)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    database_engine = create_database_engine(
        DatabaseConfig(tmp_path / "upvote.sqlite3")
    )
    try:
        upgrade_test_database(database_engine)
        yield database_engine
    finally:
        database_engine.dispose()


def test_save_posts_adds_only_new_reddit_ids_across_runs(engine: Engine) -> None:
    first = RedditPost(
        "What's your favorite book?",
        "https://www.reddit.com/r/AskReddit/comments/abc/",
        7,
        "Какая ваша любимая книга?",
    )
    repeated = RedditPost(
        first.title,
        "https://www.reddit.com/comments/abc/?utm_source=test",
        12,
        "Какая книга вам нравится больше всего?",
    )
    second = RedditPost(
        "What changed?", "https://www.reddit.com/r/AskReddit/comments/def/", 5
    )

    started_at = datetime.now(UTC).replace(microsecond=0)
    save_posts([first, repeated], engine)
    save_posts([repeated, second], engine)
    save_posts([], engine)

    with engine.connect() as database:
        rows = database.exec_driver_sql(
            "SELECT reddit_id, title, url, comment_count, translated_title FROM posts ORDER BY reddit_id"
        ).fetchall()
        timestamps = database.scalars(select(Post.created_at)).all()
    assert rows == [
        ("abc", first.title, first.url, 7, first.translated_title),
        ("def", second.title, second.url, 5, None),
    ]
    assert len(timestamps) == 2
    assert all(
        started_at <= timestamp.replace(tzinfo=UTC) <= datetime.now(UTC)
        for timestamp in timestamps
    )


def test_save_posts_leaves_batch_unsaved_when_a_post_has_no_id(engine: Engine) -> None:
    valid = RedditPost("Valid", "https://www.reddit.com/comments/abc/", 7)
    invalid = RedditPost("Invalid", "https://www.reddit.com/r/AskReddit/", 5)

    with pytest.raises(ValueError, match="Не удалось прочитать ID"):
        save_posts([valid, invalid], engine)

    with engine.connect() as database:
        assert database.exec_driver_sql("SELECT reddit_id FROM posts").fetchall() == []


def test_migrate_database_preserves_legacy_posts(tmp_path: Path) -> None:
    database_path = tmp_path / "upvote.sqlite3"
    old = ("abc", "Original", "https://www.reddit.com/comments/abc/", 7)
    with closing(sqlite3.connect(database_path)) as database, database:
        database.execute("""
            CREATE TABLE posts (
                reddit_id TEXT NOT NULL PRIMARY KEY,
                title TEXT NOT NULL,
                url TEXT NOT NULL,
                comment_count INTEGER NOT NULL
            )
        """)
        database.execute("INSERT INTO posts VALUES (?, ?, ?, ?)", old)

    database_engine = create_database_engine(DatabaseConfig(database_path))
    try:
        upgrade_test_database(database_engine, "0001")
        upgrade_test_database(database_engine)
        upgrade_test_database(database_engine)
        with database_engine.connect() as database:
            row = database.execute(select(Post)).one()
            assert tuple(row[:5]) == (*old, None)
            assert isinstance(row.created_at, datetime)
            assert (
                database.exec_driver_sql(
                    "SELECT version_num FROM alembic_version"
                ).scalar_one()
                == "0002"
            )

        save_posts([RedditPost("Changed", old[2], 12, "Перевод")], database_engine)
        with database_engine.connect() as database:
            assert database.execute(select(Post)).one() == (
                *old,
                "Перевод",
                row.created_at,
            )
    finally:
        database_engine.dispose()
