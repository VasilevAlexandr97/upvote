from asyncio import get_running_loop, to_thread
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from typing import ClassVar

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.screen import Screen
from textual.widgets import Footer, Header, OptionList, Static
from textual.widgets.option_list import Option

from upvote.comments import (
    CommentLoadError,
    RedditComment,
    RedditCommentParser,
    RedditDiscussion,
)
from upvote.config import VideoConfig
from upvote.posts import RedditPost
from upvote.translation import PolzaCommentTranslator
from upvote.video import VideoExportError
from upvote.video.backgrounds import list_backgrounds
from upvote.video.export import SELECTION_LIMIT, ExportVideo, VideoSelection
from upvote.video.picker import BackgroundPicker
from upvote.video.review import ExportReview

DiscussionLoader = Callable[[RedditPost], Awaitable[RedditDiscussion]]
CommentTranslator = Callable[[list[RedditComment]], Awaitable[list[RedditComment]]]


def _post_title(post: RedditPost) -> str:
    return " ".join((post.translated_title or post.title).split())


def _comment_details(comment: RedditComment) -> str:
    parts = [f"u/{comment.author}"] if comment.author else []
    if comment.score is not None:
        parts.append(f"рейтинг {comment.score}")
    return " · ".join(parts)


class DiscussionScreen(Screen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "back", "К постам", priority=True),
        Binding("space", "toggle_comment", "Отметить", priority=True),
        Binding("v", "choose_background", "Собрать видео"),
    ]

    def __init__(
        self,
        post: RedditPost,
        load_discussion: DiscussionLoader,
        translate_comments: CommentTranslator | None,
        background_dir: Path,
        export: ExportVideo | None,
    ) -> None:
        super().__init__()
        self.post = post
        self.discussion_loader = load_discussion
        self.translate_comments = translate_comments
        self.background_dir = background_dir
        self.export = export
        self.comments: dict[str, RedditComment] = {}
        self.selected: dict[str, None] = {}
        self.post_body: str | None = None
        self.translating = False

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(_post_title(self.post), id="discussion-title", markup=False)
        yield Static("Загружаем комментарии…", id="discussion-status", markup=False)
        yield OptionList(id="comments", markup=False)
        with VerticalScroll(id="discussion-scroll", can_focus=True):
            yield Static(id="discussion-body", markup=False)
        yield Footer()

    def on_mount(self) -> None:
        self.query_one(OptionList).focus()
        self.load_discussion()

    def action_back(self) -> None:
        self.dismiss()

    def action_toggle_comment(self) -> None:
        option = self.query_one(OptionList).highlighted_option
        if option is None or option.id is None:
            return
        if option.id in self.selected:
            del self.selected[option.id]
        elif len(self.selected) == SELECTION_LIMIT:
            self.notify(
                f"Можно выбрать до {SELECTION_LIMIT} ответов. Снимите одну отметку."
            )
            return
        else:
            self.selected[option.id] = None
        self._refresh_options()
        self._update_status()

    def action_choose_background(self) -> None:
        if self.export is None:
            self.notify(
                "Для экспорта укажите POLZA_KEY в окружении.", severity="warning"
            )
            return
        if not self.selected:
            self.notify("Отметьте хотя бы один ответ клавишей Space.")
            return
        if self.translating:
            self.notify("Подождите, пока Upvote закончит перевод обсуждения.")
            return
        try:
            backgrounds = list_backgrounds(self.background_dir)
        except VideoExportError as error:
            self.notify(str(error), severity="error")
            return
        if not backgrounds:
            self.notify(
                f"Добавьте фоновое видео в {self.background_dir}.", severity="warning"
            )
            return
        selection = VideoSelection(
            self.post,
            self.post_body,
            tuple(self.comments[key] for key in self.selected),
        )
        self.app.push_screen(BackgroundPicker(backgrounds, selection, self.export))

    def on_option_list_option_highlighted(
        self, event: OptionList.OptionHighlighted
    ) -> None:
        self._show_preview(reset_scroll=True)

    @work
    async def load_discussion(self) -> None:
        try:
            discussion = await self.discussion_loader(self.post)
        except CommentLoadError as error:
            if self.is_current:
                self.query_one("#discussion-status", Static).update(str(error))
            return

        if not self.is_current:
            return
        self.post_body = discussion.post_body
        comments = discussion.comments
        if not comments:
            self.query_one("#discussion-status", Static).update(
                "У поста нет доступных комментариев первого уровня."
            )
            return

        self.translating = self.translate_comments is not None
        self.comments = {comment.reddit_id: comment for comment in comments}
        options = self.query_one(OptionList)
        options.set_options(
            Option(self._comment_prompt(comment), id=comment.reddit_id)
            for comment in comments
        )
        options.highlighted = 0
        self._update_status()
        if self.translate_comments is not None:
            translated = await self.translate_comments(comments)
            if self.is_current:
                self.translating = False
                self.comments.update(
                    (comment.reddit_id, comment) for comment in translated
                )
                self._refresh_options()
                self._show_preview(reset_scroll=False)
                self._update_status()

    def _update_status(self) -> None:
        summary = f"Комментарии · Top · {len(self.comments)} · Выбрано {len(self.selected)}/{SELECTION_LIMIT}"
        if self.translating:
            summary += " · Переводим…"
        elif originals := sum(
            comment.translated_body is None for comment in self.comments.values()
        ):
            summary += f" · В оригинале: {originals}"
        self.query_one("#discussion-status", Static).update(summary)

    def _refresh_options(self) -> None:
        options = self.query_one(OptionList)
        numbers = {key: number for number, key in enumerate(self.selected, start=1)}
        for key, comment in self.comments.items():
            options.replace_option_prompt(
                key, self._comment_prompt(comment, numbers.get(key))
            )

    def _comment_prompt(self, comment: RedditComment, number: int | None = None) -> str:
        mark = f"[{number}]" if number is not None else "[ ]"
        excerpt = " ".join((comment.translated_body or comment.body).split())
        if len(excerpt) > 90:
            excerpt = excerpt[:89] + "…"
        details = _comment_details(comment)
        return f"{mark}  {details} · {excerpt}" if details else f"{mark}  {excerpt}"

    def _show_preview(self, *, reset_scroll: bool) -> None:
        option = self.query_one(OptionList).highlighted_option
        if option is None or option.id is None:
            return
        comment = self.comments[option.id]
        details = _comment_details(comment)
        text = comment.translated_body or comment.body
        self.query_one("#discussion-body", Static).update(
            f"{details}\n{text}" if details else text
        )
        if reset_scroll:
            self.query_one(VerticalScroll).scroll_home(animate=False)


class UpvoteApp(App[None]):
    TITLE = "Upvote"
    SUB_TITLE = "r/AskReddit · Rising"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("q", "quit", "Выйти", priority=True)
    ]
    CSS = """
    #post-count, #discussion-title {
        padding: 1 2 0 2;
        text-style: bold;
    }

    #post-keys, #discussion-status {
        padding: 0 2 1 2;
        color: $text-muted;
    }

    #posts, #comments, #discussion-scroll {
        height: 1fr;
        margin: 0 2 1 2;
        border: round $primary;
    }

    #discussion-scroll { height: 2fr; }

    #discussion-body {
        padding: 1 2;
    }
    """

    def __init__(
        self,
        posts: list[RedditPost],
        load_discussion: DiscussionLoader,
        translate_comments: CommentTranslator | None = None,
        *,
        background_dir: Path = VideoConfig.background_dir,
        export: ExportVideo | None = None,
    ) -> None:
        super().__init__()
        self.posts = posts
        self.load_discussion = load_discussion
        self.translate_comments = translate_comments
        self.background_dir = background_dir
        self.export = export

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(f"Постов в ленте: {len(self.posts)}", id="post-count")
        if self.posts:
            yield Static("↑ ↓ Выбрать    Enter Открыть", id="post-keys")
            yield OptionList(
                *(
                    f"{_post_title(post)}  ·  {post.comment_count} комм."
                    for post in self.posts
                ),
                id="posts",
                markup=False,
            )
        else:
            yield Static("В ленте нет доступных постов.", id="post-keys")
        yield Footer()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list.id == "posts" and event.option_list.screen is self.screen:
            self.push_screen(
                DiscussionScreen(
                    self.posts[event.option_index],
                    self.load_discussion,
                    self.translate_comments,
                    self.background_dir,
                    self.export,
                )
            )

    async def action_quit(self) -> None:
        if isinstance(self.screen, ExportReview) and self.screen.rendering:
            self.notify("Дождитесь завершения экспорта.")
            return
        await super().action_quit()


def run_tui(
    posts: list[RedditPost],
    parser: RedditCommentParser,
    translator: PolzaCommentTranslator | None,
    *,
    video: VideoConfig,
    export: ExportVideo | None,
) -> None:
    with ThreadPoolExecutor(max_workers=1) as browser_executor:

        async def load_discussion(post: RedditPost) -> RedditDiscussion:
            return await get_running_loop().run_in_executor(
                browser_executor, parser.parse, post
            )

        async def translate_comments(
            comments: list[RedditComment],
        ) -> list[RedditComment]:
            assert translator is not None
            cancelled = Event()
            try:
                return await to_thread(
                    translator.translate, comments, cancelled=cancelled
                )
            finally:
                cancelled.set()

        UpvoteApp(
            posts,
            load_discussion,
            translate_comments if translator is not None else None,
            background_dir=video.background_dir,
            export=export,
        ).run()
