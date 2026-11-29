import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit

from sqlalchemy import Engine, Text, and_, func
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from upvote.database import Base


class Post(Base):
    __tablename__ = "posts"

    reddit_id: Mapped[str] = mapped_column(Text, primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    comment_count: Mapped[int]
    translated_title: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        server_default=func.current_timestamp()
    )


@dataclass(frozen=True)
class RedditPost:
    title: str
    url: str
    comment_count: int
    translated_title: str | None = None

    @property
    def reddit_id(self) -> str:
        path = urlsplit(self.url).path.lower()
        match = re.match(r"/(?:r/[^/]+/)?comments/([a-z0-9]+)(?:/|$)", path)
        if match is None:
            raise ValueError(f"Не удалось прочитать ID поста Reddit: {self.url}")
        return match[1]


def save_posts(posts: Iterable[RedditPost], engine: Engine) -> None:
    rows = [
        {
            "reddit_id": post.reddit_id,
            "title": post.title,
            "url": post.url,
            "comment_count": post.comment_count,
            "translated_title": post.translated_title,
        }
        for post in posts
    ]
    if not rows:
        return

    statement = insert(Post)
    statement = statement.on_conflict_do_update(
        index_elements=[Post.reddit_id],
        set_={"translated_title": statement.excluded.translated_title},
        where=and_(
            Post.translated_title.is_(None),
            statement.excluded.translated_title.is_not(None),
        ),
    )
    with engine.begin() as connection:
        connection.execute(statement, rows)
