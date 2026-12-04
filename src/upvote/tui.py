from asyncio import get_running_loop, to_thread
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from typing import ClassVar

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.screen import Screen
from textual.widgets import Footer, Header, OptionList, Static

from upvote.comments import CommentLoadError, RedditComment, RedditCommentParser
from upvote.posts import RedditPost
from upvote.translation import PolzaCommentTranslator

CommentLoader = Callable[[RedditPost], Awaitable[list[RedditComment]]]
CommentTranslator = Callable[[list[RedditComment]], Awaitable[list[RedditComment]]]


def _post_title(post: RedditPost) -> str:
    return " ".join((post.translated_title or post.title).split())


class DiscussionScreen(Screen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "back", "К постам", priority=True)
    ]

    def __init__(
        self,
        post: RedditPost,
        load_comments: CommentLoader,
        translate_comments: CommentTranslator | None,
    ) -> None:
        super().__init__()
        self.post = post
        self.load_comments = load_comments
        self.translate_comments = translate_comments

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(_post_title(self.post), id="discussion-title", markup=False)
        yield Static("Загружаем комментарии…", id="discussion-status", markup=False)
        with VerticalScroll(id="discussion-scroll", can_focus=True):
            yield Static(id="discussion-body", markup=False)
        yield Footer()

    def on_mount(self) -> None:
        self.query_one(VerticalScroll).focus()
        self.load_discussion()

    def action_back(self) -> None:
        self.dismiss()

    @work
    async def load_discussion(self) -> None:
        try:
            comments = await self.load_comments(self.post)
        except CommentLoadError as error:
            if self.is_current:
                self.query_one("#discussion-status", Static).update(str(error))
            return

        if not self.is_current:
            return
        if not comments:
            self.query_one("#discussion-status", Static).update(
                "У поста нет доступных комментариев первого уровня."
            )
            return

        self._display_comments(
            comments, translating=self.translate_comments is not None
        )
        if self.translate_comments is not None:
            translated = await self.translate_comments(comments)
            if self.is_current:
                self._display_comments(translated, translating=False)

    def _display_comments(
        self, comments: list[RedditComment], *, translating: bool
    ) -> None:
        summary = f"Комментарии · Top · {len(comments)}"
        if translating:
            summary += " · Переводим…"
        elif originals := sum(comment.translated_body is None for comment in comments):
            summary += f" · В оригинале: {originals}"
        self.query_one("#discussion-status", Static).update(summary)

        blocks = []
        for comment in comments:
            details = [f"u/{comment.author}"] if comment.author else []
            if comment.score is not None:
                details.append(f"рейтинг {comment.score}")
            header = " · ".join(details)
            text = comment.translated_body or comment.body
            blocks.append(f"{header}\n{text}" if header else text)
        self.query_one("#discussion-body", Static).update("\n\n".join(blocks))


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

    #posts, #discussion-scroll {
        height: 1fr;
        margin: 0 2 1 2;
        border: round $primary;
    }

    #discussion-body {
        padding: 1 2;
    }
    """

    def __init__(
        self,
        posts: list[RedditPost],
        load_comments: CommentLoader,
        translate_comments: CommentTranslator | None = None,
    ) -> None:
        super().__init__()
        self.posts = posts
        self.load_comments = load_comments
        self.translate_comments = translate_comments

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
        if event.option_list.screen is self.screen:
            self.push_screen(
                DiscussionScreen(
                    self.posts[event.option_index],
                    self.load_comments,
                    self.translate_comments,
                )
            )


def run_tui(
    posts: list[RedditPost],
    parser: RedditCommentParser,
    translator: PolzaCommentTranslator | None,
) -> None:
    with ThreadPoolExecutor(max_workers=1) as browser_executor:

        async def load_comments(post: RedditPost) -> list[RedditComment]:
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
            posts, load_comments, translate_comments if translator is not None else None
        ).run()
