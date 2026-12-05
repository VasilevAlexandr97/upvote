from asyncio import to_thread
from pathlib import Path
from typing import ClassVar

from textual import work
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.screen import Screen
from textual.widgets import Footer, Header, OptionList, Static
from textual.widgets.option_list import Option

from upvote.video import VideoExportError
from upvote.video.export import ExportVideo, VideoSelection


def _summary(selection: VideoSelection, background: Path) -> str:
    title = " ".join((selection.post.translated_title or selection.post.title).split())
    lines = [
        f"Пост · {title}",
        f"Фон · {background.name}",
        f"Финальная фраза · {selection.outro or 'Без финальной фразы'}",
        "",
        f"Ответы в порядке появления · {len(selection.comments)}",
    ]
    for number, comment in enumerate(selection.comments, start=1):
        excerpt = " ".join((comment.translated_body or comment.body).split())
        if len(excerpt) > 90:
            excerpt = excerpt[:89] + "…"
        author = f"u/{comment.author} · " if comment.author else ""
        lines.append(f"{number}. {author}{excerpt}")
    return "\n".join(lines)


class ExportReview(Screen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "back", "Назад", priority=True)
    ]
    DEFAULT_CSS = """
    #export-title { padding: 1 2; text-style: bold; }
    #export-summary { height: 1fr; min-height: 3; margin: 0 2; }
    #export-status { height: auto; padding: 0 2; }
    #export-actions { height: auto; margin: 1 2; border: round $primary; }
    """

    def __init__(
        self, selection: VideoSelection, background: Path, export: ExportVideo
    ) -> None:
        super().__init__()
        self.selection = selection
        self.background = background
        self.export = export
        self.rendering = False
        self.result: Path | None = None

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("Проверьте настройки видео", id="export-title")
        with VerticalScroll(id="export-summary", can_focus=True):
            yield Static(_summary(self.selection, self.background), markup=False)
        yield Static(id="export-status", markup=False)
        yield OptionList(
            Option("Создать видео", id="create"),
            Option("Начать заново", id="restart"),
            id="export-actions",
            markup=False,
        )
        yield Footer()

    def on_mount(self) -> None:
        self.query_one(OptionList).focus()

    def action_back(self) -> None:
        if self.rendering:
            self.notify("Дождитесь завершения экспорта.")
        elif self.result is not None:
            self.app.call_later(self._return_to_posts)
        else:
            self.dismiss()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        if self.rendering or not self.is_current:
            return
        if event.option_id == "create" and self.result is None:
            self.rendering = True
            event.option_list.disabled = True
            self.query_one("#export-status", Static).update("Готовим экспорт…")
            self.render_video()
        elif event.option_id == "restart":
            self.app.call_later(self._return_to_posts)
        elif event.option_id == "finish":
            self.app.exit()

    async def _return_to_posts(self) -> None:
        app = self.app
        while len(app.screen_stack) > 1:
            await app.pop_screen()

    @work
    async def render_video(self) -> None:
        app = self.app
        status = self.query_one("#export-status", Static)
        actions = self.query_one(OptionList)

        def progress(message: str) -> None:
            app.call_from_thread(status.update, message)

        try:
            self.result = await to_thread(
                self.export, self.selection, self.background, progress
            )
        except VideoExportError as error:
            status.update(str(error))
            actions.replace_option_prompt("create", "Повторить экспорт")
        else:
            self.query_one("#export-title", Static).update("Видео сохранено")
            self.query_one("#export-summary", VerticalScroll).display = False
            status.update(str(self.result))
            actions.set_options(
                [Option("Закончить", id="finish"), Option("Создать ещё", id="restart")]
            )
        finally:
            self.rendering = False
            actions.disabled = False
            actions.focus()
