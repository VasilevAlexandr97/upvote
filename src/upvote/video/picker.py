from dataclasses import replace
from pathlib import Path
from typing import ClassVar

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.screen import Screen
from textual.widgets import Footer, Header, OptionList, Static

from upvote.video.export import ExportVideo, VideoSelection
from upvote.video.review import ExportReview

OUTRO_PHRASES = (
    "Как бы звучал твой ответ?",
    "Какой из ответов тебе ближе?",
    "А что ты думаешь? Поделись в комментариях.",
    "Что ещё можно добавить к этим ответам?",
    "Есть другой вариант? Поделись в комментариях.",
)


class BackgroundPicker(Screen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "back", "К ответам", priority=True)
    ]
    DEFAULT_CSS = """
    #background-title, #video-status { padding: 1 2; }
    #backgrounds { height: 1fr; margin: 0 2 1 2; border: round $primary; }
    """

    def __init__(
        self,
        backgrounds: list[Path],
        selection: VideoSelection,
        export: ExportVideo,
    ) -> None:
        super().__init__()
        self.backgrounds = backgrounds
        self.selection = selection
        self.export = export

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("Выберите фоновое видео", id="background-title")
        yield OptionList(
            *(path.name for path in self.backgrounds), id="backgrounds", markup=False
        )
        yield Static("Enter · Выбрать финальную фразу", id="video-status", markup=False)
        yield Footer()

    def on_mount(self) -> None:
        self.query_one(OptionList).focus()

    def action_back(self) -> None:
        self.dismiss()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        if self.is_current:
            self.app.push_screen(
                OutroPicker(
                    self.backgrounds[event.option_index], self.selection, self.export
                )
            )


class OutroPicker(Screen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "back", "К выбору фона", priority=True)
    ]
    DEFAULT_CSS = """
    #outro-title, #video-status { padding: 1 2; }
    #outros { height: 1fr; margin: 0 2 1 2; border: round $primary; }
    """

    def __init__(
        self, background: Path, selection: VideoSelection, export: ExportVideo
    ) -> None:
        super().__init__()
        self.background = background
        self.selection = selection
        self.export = export

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("Выберите финальную фразу", id="outro-title")
        yield OptionList(
            "Без финальной фразы", *OUTRO_PHRASES, id="outros", markup=False
        )
        yield Static("Enter · Проверить настройки", id="video-status", markup=False)
        yield Footer()

    def on_mount(self) -> None:
        self.query_one(OptionList).focus()

    def action_back(self) -> None:
        self.dismiss()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        if not self.is_current:
            return
        outro = OUTRO_PHRASES[event.option_index - 1] if event.option_index else None
        self.app.push_screen(
            ExportReview(
                replace(self.selection, outro=outro), self.background, self.export
            )
        )
