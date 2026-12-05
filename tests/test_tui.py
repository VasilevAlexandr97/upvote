from asyncio import CancelledError, Event, run
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
from textual.containers import VerticalScroll
from textual.widgets import OptionList, Static

from upvote.comments import CommentLoadError, RedditComment, RedditDiscussion
from upvote.posts import RedditPost
from upvote.tui import DiscussionScreen, UpvoteApp
from upvote.video import VideoExportError
from upvote.video.export import VideoSelection
from upvote.video.picker import OUTRO_PHRASES, BackgroundPicker, OutroPicker
from upvote.video.review import ExportReview

FIRST_POST = RedditPost("First [b]", "https://www.reddit.com/comments/a/", 45)
SECOND_POST = RedditPost("Second", "https://www.reddit.com/comments/b/", 12, "Второй")


def test_keyboard_opens_selected_post_and_ignores_a_closed_discussion() -> None:
    async def scenario() -> None:
        finish_previous = Event()
        requested: list[RedditPost] = []
        translated = "Перевод [bold]\n" * 50

        async def load_comments(post: RedditPost) -> RedditDiscussion:
            requested.append(post)
            if post == SECOND_POST:
                with suppress(CancelledError):
                    await finish_previous.wait()
                return RedditDiscussion([RedditComment("c2", "Ответ закрытого экрана")])
            return RedditDiscussion(
                [
                    RedditComment("c1", "Text", "reader", translated, score=-2),
                    RedditComment("c3", "Оригинал"),
                ]
            )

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
            assert body.count("рейтинг") == 1
            assert "Ответ закрытого экрана" not in body
            assert "В оригинале: 1" in str(
                app.screen.query_one("#discussion-status", Static).render()
            )
            scroll = app.screen.query_one(VerticalScroll)
            assert app.focused is app.screen.query_one(OptionList)
            await pilot.press("tab", "pagedown")
            await pilot.pause()
            assert scroll.scroll_target_y > 0
            await pilot.press("shift+tab", "down")
            assert (
                str(app.screen.query_one("#discussion-body", Static).render())
                == "Оригинал"
            )

            await pilot.press("q")

    run(scenario())


@pytest.mark.parametrize(
    ("error", "status"),
    [(False, "нет доступных комментариев"), (True, "Reddit недоступен")],
)
def test_discussion_displays_empty_and_error_states(error: bool, status: str) -> None:
    async def scenario() -> None:
        async def load_comments(post: RedditPost) -> RedditDiscussion:
            assert post == FIRST_POST
            if error:
                raise CommentLoadError("Reddit недоступен")
            return RedditDiscussion([])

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

        second = RedditComment("c2", "Second comment")

        async def load_comments(_post: RedditPost) -> RedditDiscussion:
            return RedditDiscussion([second, original])

        async def translate_comments(
            comments: list[RedditComment],
        ) -> list[RedditComment]:
            assert comments == [second, original]
            await finish_translation.wait()
            return [comments[0], replace(comments[1], translated_body="Перевод")]

        app = UpvoteApp([FIRST_POST], load_comments, translate_comments)
        async with app.run_test() as pilot:
            await pilot.press("enter")
            await pilot.pause()
            await pilot.press("down", "space")
            body = app.screen.query_one("#discussion-body", Static)
            status = app.screen.query_one("#discussion-status", Static)
            assert str(body.render()) == "рейтинг 0\nOriginal comment"
            assert "Переводим…" in str(status.render())

            finish_translation.set()
            await pilot.pause()
            assert str(body.render()) == "рейтинг 0\nПеревод"
            options = app.screen.query_one(OptionList)
            assert options.highlighted == 1
            assert str(options.get_option_at_index(1).prompt).startswith("[1]")
            assert "Выбрано 1/10" in str(status.render())

    run(scenario())


def test_export_uses_marking_order_limit_and_selected_background(
    tmp_path: Path,
) -> None:
    comments = [RedditComment(f"c{index}", f"Ответ {index}") for index in range(11)]
    (tmp_path / "2.mp4").touch()
    background = tmp_path / "1.mp4"
    background.touch()
    output = tmp_path / "result.mp4"
    export = Mock(side_effect=[VideoExportError("Сбой сборки."), output])

    async def load_discussion(_post: RedditPost) -> RedditDiscussion:
        return RedditDiscussion(comments, "Текст поста")

    async def scenario() -> None:
        app = UpvoteApp(
            [FIRST_POST], load_discussion, background_dir=tmp_path, export=export
        )
        async with app.run_test() as pilot:
            await pilot.press("enter")
            await pilot.press("down", "space", "up", "space")
            for index in range(1, 11):
                await pilot.press("down")
                if index > 1:
                    await pilot.press("space")

            options = app.screen.query_one(OptionList)
            assert str(options.get_option_at_index(10).prompt).startswith("[ ]")
            assert str(options.get_option_at_index(0).prompt).startswith("[2]")
            await pilot.press("home", "down", "down", "space", "end", "space", "v")
            assert isinstance(app.screen, BackgroundPicker)
            await pilot.press("enter")
            assert isinstance(app.screen, OutroPicker)
            await pilot.press("down", "enter")
            assert isinstance(app.screen, ExportReview)
            settings = str(
                app.screen.query_one("#export-summary Static", Static).render()
            )
            assert f"Пост · {FIRST_POST.title}" in settings
            assert f"Фон · {background.name}" in settings
            assert f"Финальная фраза · {OUTRO_PHRASES[0]}" in settings
            assert "1. Ответ 1\n2. Ответ 0" in settings
            export.assert_not_called()

            await pilot.press("escape")
            assert isinstance(app.screen, OutroPicker)
            assert app.screen.query_one(OptionList).highlighted == 1
            await pilot.press("enter", "enter")
            await app.workers.wait_for_complete()
            status = app.screen.query_one("#export-status", Static)
            actions = app.screen.query_one(OptionList)
            assert "Сбой сборки" in str(status.render())
            assert str(actions.get_option_at_index(0).prompt) == "Повторить экспорт"

            await pilot.press("enter")
            await app.workers.wait_for_complete()
            assert str(status.render()) == str(output)
            assert not app.screen.query_one("#export-summary").display
            assert [str(option.prompt) for option in actions.options] == [
                "Закончить",
                "Создать ещё",
            ]
            assert export.call_count == 2
            for recorded in export.call_args_list:
                selection, selected_background, progress = recorded.args
                assert selection == VideoSelection(
                    FIRST_POST,
                    "Текст поста",
                    (comments[1], comments[0], *comments[3:]),
                    outro=OUTRO_PHRASES[0],
                )
                assert selected_background == background
                assert callable(progress)

            await pilot.press("end", "enter")
            assert len(app.screen_stack) == 1
            assert app.screen.query_one("#posts", OptionList).highlighted == 0
            await pilot.press("enter")
            assert isinstance(app.screen, DiscussionScreen)
            assert "Выбрано 0/10" in str(
                app.screen.query_one("#discussion-status", Static).render()
            )

    run(scenario())


def test_export_can_restart_before_render_and_finish_afterwards(tmp_path: Path) -> None:
    background = tmp_path / "1.mp4"
    background.touch()
    (tmp_path / "2.mp4").touch()
    response = RedditComment("c1", "Ответ")
    export = Mock(return_value=tmp_path / "result.mp4")

    async def load_discussion(_post: RedditPost) -> RedditDiscussion:
        return RedditDiscussion([response])

    async def scenario() -> None:
        app = UpvoteApp(
            [FIRST_POST], load_discussion, background_dir=tmp_path, export=export
        )
        async with app.run_test() as pilot:
            await pilot.press("enter", "space", "v", "down", "enter", "escape")
            assert isinstance(app.screen, BackgroundPicker)
            assert app.screen.query_one(OptionList).highlighted == 1
            export.assert_not_called()

            await pilot.press("up", "enter", "enter")
            assert isinstance(app.screen, ExportReview)
            summary = app.screen.query_one("#export-summary Static", Static)
            assert "Без финальной фразы" in str(summary.render())
            await pilot.press("end", "enter")
            assert len(app.screen_stack) == 1
            export.assert_not_called()

            await pilot.press("enter", "space", "v", "enter", "enter", "enter")
            await app.workers.wait_for_complete()
            selection, selected_background, _progress = export.call_args.args
            assert selection == VideoSelection(FIRST_POST, None, (response,))
            assert selected_background == background
            await pilot.press("home", "enter")
            assert app.return_code == 0
            assert export.call_count == 1

    run(scenario())
