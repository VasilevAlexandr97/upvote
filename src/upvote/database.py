from sqlite3 import LEGACY_TRANSACTION_CONTROL

from sqlalchemy import URL, Engine, create_engine
from sqlalchemy.orm import DeclarativeBase

from upvote.config import DatabaseConfig


class Base(DeclarativeBase):
    pass


def create_database_engine(config: DatabaseConfig) -> Engine:
    return create_engine(
        URL.create("sqlite", database=str(config.path.absolute())),
        connect_args={"autocommit": LEGACY_TRANSACTION_CONTROL},
    )
