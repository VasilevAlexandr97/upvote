import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from upvote.video import VideoExportError

_WIDTH = 920
_HEIGHT = 840
_PADDING = 46
_TEXT_WIDTH = _WIDTH - 2 * _PADDING
_MAX_LINES = 12
_MAX_LINE_CHARS = 250
_LINE_HEIGHT = 53


@dataclass(frozen=True)
class CardPage:
    label: str
    lines: tuple[str, ...]

    @property
    def speech(self) -> str:
        return "".join(self.lines).strip()


class CardRenderer:
    def __init__(self, font: str) -> None:
        try:
            self.body_font = ImageFont.truetype(font, 42)
            self.label_font = ImageFont.truetype(font, 27)
        except OSError:
            raise VideoExportError(f"Не удалось загрузить шрифт {font}.") from None

    def paginate(self, label: str, text: str) -> Iterator[CardPage]:
        lines: list[str] = []
        for paragraph in text.splitlines(keepends=True):
            lines.extend(self._wrap(paragraph))

        start = 0
        while start < len(lines):
            if not lines[start].strip():
                start += 1
                continue
            end = min(start + _MAX_LINES, len(lines))
            if end < len(lines):
                for boundary in range(end, start + _MAX_LINES // 2, -1):
                    line = lines[boundary - 1]
                    if line.endswith("\n") or line.rstrip().endswith(
                        (".", "!", "?", "…")
                    ):
                        end = boundary
                        break
            page_lines = lines[start:end]
            while not page_lines[-1].strip():
                page_lines.pop()
            yield CardPage(label, tuple(page_lines))
            start = end

    def _fits(self, text: str) -> bool:
        text = text.rstrip()
        return (
            len(text) <= _MAX_LINE_CHARS
            and self.body_font.getlength(text) <= _TEXT_WIDTH
        )

    def _wrap(self, paragraph: str) -> Iterator[str]:
        current = ""
        for word in re.findall(r"\S+[^\S\n]*", paragraph):
            if current and not self._fits(current + word):
                yield current
                current = ""
            if not self._fits(word):
                # Break an unspaced token only when it cannot fit on a line.
                for character in word:
                    if not self._fits(current + character):
                        yield current
                        current = ""
                    current += character
            else:
                current += word

        if current or paragraph.endswith("\n"):
            yield current + ("\n" if paragraph.endswith("\n") else "")

    def render(self, page: CardPage, path: Path) -> None:
        image = Image.new("RGBA", (_WIDTH, _HEIGHT))
        draw = ImageDraw.Draw(image)
        card_height = 136 + len(page.lines) * _LINE_HEIGHT
        top = (_HEIGHT - card_height) // 2
        draw.rounded_rectangle(
            (0, top, _WIDTH - 1, top + card_height),
            radius=30,
            fill="#161e29f5",
            outline="#566676",
            width=2,
        )
        draw.rounded_rectangle((25, top + 39, 31, top + 65), radius=3, fill="#7de2c4")
        draw.text(
            (_PADDING, top + 39), page.label, font=self.label_font, fill="#a8d7ce"
        )
        for index, line in enumerate(page.lines):
            draw.text(
                (_PADDING, top + 89 + index * _LINE_HEIGHT),
                line.rstrip(),
                font=self.body_font,
                fill="#f7f8fb",
            )
        image.save(path)
