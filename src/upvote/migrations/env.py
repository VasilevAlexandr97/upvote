from alembic import context
from sqlalchemy import Engine

from upvote.config import load_config
from upvote.database import create_database_engine
from upvote.posts import Post


def run_migrations_online(engine: Engine) -> None:
    with engine.begin() as connection:
        # Lock before Alembic reads its version so concurrent upgrades run in order.
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        context.configure(
            connection=connection,
            target_metadata=Post.metadata,
            render_as_batch=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    context.configure(dialect_name="sqlite", literal_binds=True, transactional_ddl=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = context.config.attributes.get("engine")
    if engine is None:
        config = load_config(require_reddit_credentials=False)
        engine = create_database_engine(config.database)
        try:
            run_migrations_online(engine)
        finally:
            engine.dispose()
    else:
        run_migrations_online(engine)
