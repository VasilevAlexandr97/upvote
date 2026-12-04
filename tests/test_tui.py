from asyncio import CancelledError, Event, run
from contextlib import suppress
from dataclasses import replace

import pytest
from textual.containers import VerticalScroll
from textual.widgets import OptionList, Static

from upvote.comments import CommentLoadError, RedditComment
from upvote.posts import RedditPost
from upvote.tui import DiscussionScreen, UpvoteApp

FIRST_POST = RedditPost("First [b]", "https://www.reddit.com/comments/a/", 45)
SECOND_POST = RedditPost("Second", "https://www.reddit.com/comments/b/", 12, "Второй")


def test_keyboard_opens_selected_post_and_ignores_a_closed_discussion() -> None:
    async def scenario() -> None:
        finish_previous = Event()
        requested: list[RedditPost] = []
        translated = "Перевод [bold]\n" * 50

        async def load_comments(post: RedditPost) -> list[RedditComment]:
            requested.append(post)
            if post == SECOND_POST:
                with suppress(CancelledError):
                    await finish_previous.wait()
                return [RedditComment("c2", "Ответ закрытого экрана")]
            return [
                RedditComment("c1", "Text", "reader", translated, score=-2),
                RedditComment("c3", "Оригинал"),
            ]

        app = UpvoteApp([FIRST_POST, SECOND_POST], load_comments)
        async with app.run_test() as pilot:
            posts = app.query_one(OptionList)
            assert posts.option_count == 2
            assert "Второй" in str(posts.get_option_at_index(1).prompt)
            assert requested == []

            await pilot.press("down", "enter")
            await pilot.pause()
            assert requested == [SECOND_POST]
            assert isinstance(app.screen, DiscussionScreen)
            assert "Загружаем" in str(
                app.screen.query_one("#discussion-status", Static).render()
            )

            await pilot.press("escape")
            assert posts.highlighted == 1
            assert app.focused is posts

            await pilot.press("up", "enter")
            finish_previous.set()
            await pilot.pause()
            assert requested == [SECOND_POST, FIRST_POST]
            assert isinstance(app.screen, DiscussionScreen)
            assert app.screen.post == FIRST_POST
            body = str(app.screen.query_one("#discussion-body", Static).render())
            assert "u/reader · рейтинг -2\nПеревод [bold]" in body
            assert "Оригинал" in body
            assert body.count("рейтинг") == 1
            assert "Ответ закрытого экрана" not in body
            assert "В оригинале: 1" in str(
                app.screen.query_one("#discussion-status", Static).render()
            )
            scroll = app.screen.query_one(VerticalScroll)
            assert app.focused is scroll
            await pilot.press("pagedown")
            await pilot.pause()
            assert scroll.scroll_target_y > 0

            await pilot.press("q")

    run(scenario())


@pytest.mark.parametrize(
    ("error", "status"),
    [(False, "нет доступных комментариев"), (True, "Reddit недоступен")],
)
def test_discussion_displays_empty_and_error_states(error: bool, status: str) -> None:
    async def scenario() -> None:
        async def load_comments(post: RedditPost) -> list[RedditComment]:
            assert post == FIRST_POST
            if error:
                raise CommentLoadError("Reddit недоступен")
            return []

        app = UpvoteApp([FIRST_POST], load_comments)
        async with app.run_test() as pilot:
            await pilot.press("enter")
            await pilot.pause()
            assert status in str(
                app.screen.query_one("#discussion-status", Static).render()
            )
            await pilot.press("escape")
            assert app.query_one(OptionList).highlighted == 0

    run(scenario())


def test_discussion_displays_originals_during_translation() -> None:
    async def scenario() -> None:
        finish_translation = Event()
        original = RedditComment("c1", "Original comment", score=0)

        async def load_comments(_post: RedditPost) -> list[RedditComment]:
            return [original]

        async def translate_comments(
            comments: list[RedditComment],
        ) -> list[RedditComment]:
            assert comments == [original]
            await finish_translation.wait()
            return [replace(original, translated_body="Перевод")]

        app = UpvoteApp([FIRST_POST], load_comments, translate_comments)
        async with app.run_test() as pilot:
            await pilot.press("enter")
            await pilot.pause()
            body = app.screen.query_one("#discussion-body", Static)
            status = app.screen.query_one("#discussion-status", Static)
            assert str(body.render()) == "рейтинг 0\nOriginal comment"
            assert "Переводим…" in str(status.render())

            finish_translation.set()
            await pilot.pause()
            assert str(body.render()) == "рейтинг 0\nПеревод"
            assert str(status.render()) == "Комментарии · Top · 1"

    run(scenario())
