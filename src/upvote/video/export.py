from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from wave import open as open_wave

from upvote.comments import RedditComment
from upvote.config import VideoConfig
from upvote.posts import RedditPost
from upvote.translation import PolzaCommentTranslator, PolzaTitleTranslator
from upvote.video import VideoExportError
from upvote.video.cards import CardRenderer
from upvote.video.ffmpeg import SAMPLE_BYTES, SAMPLE_RATE, CardTiming, FFmpeg
from upvote.video.speech import PolzaSpeech, Voice

SELECTION_LIMIT = 10
_OUTRO_PAUSE = bytes(SAMPLE_BYTES * (SAMPLE_RATE // 4))


@dataclass(frozen=True)
class VideoSelection:
    post: RedditPost
    post_body: str | None
    comments: tuple[RedditComment, ...]
    outro: str | None = None


ExportVideo = Callable[[VideoSelection, Path, Callable[[str], None]], Path]


@dataclass(frozen=True)
class _Narration:
    label: str
    text: str
    voice: Voice
    lead_in: bytes = b""


class VideoExporter:
    def __init__(
        self,
        config: VideoConfig,
        titles: PolzaTitleTranslator,
        comments: PolzaCommentTranslator,
        speech: PolzaSpeech,
        ffmpeg: FFmpeg,
    ) -> None:
        self.config = config
        self.titles = titles
        self.comments = comments
        self.speech = speech
        self.ffmpeg = ffmpeg

    def export(
        self,
        selection: VideoSelection,
        background: Path,
        progress: Callable[[str], None],
    ) -> Path:
        if not 1 <= len(selection.comments) <= SELECTION_LIMIT:
            raise VideoExportError(f"Выберите от 1 до {SELECTION_LIMIT} ответов.")
        progress("Проверяем фон и настройки…")
        self.ffmpeg.check_background(background)
        transition = self.ffmpeg.decode_transition(self.config.transition_sound)
        renderer = CardRenderer(self.config.font)
        output_dir = self.config.output_dir.resolve()

        try:
            output_dir.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix=".upvote-", dir=output_dir) as temporary_dir:
                temp = Path(temporary_dir)
                progress("Готовим русский текст…")
                narration = self._translate(selection, transition)
                speech = temp / "narration.wav"
                cards = self._prepare_media(narration, renderer, speech, progress)
                progress("Собираем видео…")
                temp_output = temp / "video.mp4"
                self.ffmpeg.render(background, speech, cards, temp_output)
                final = output_dir / f"{selection.post.reddit_id}-{uuid4().hex}.mp4"
                temp_output.replace(final)
        except OSError:
            raise VideoExportError(
                f"Не удалось сохранить видео в {output_dir}."
            ) from None
        return final

    def _translate(
        self, selection: VideoSelection, transition: bytes
    ) -> list[_Narration]:
        post = selection.post
        title = post.translated_title or self.titles.translate([post.title])[0]
        if not title:
            raise VideoExportError("Не удалось перевести заголовок поста.")
        text = title
        if selection.post_body:
            body = self.comments.translate_post_body(selection.post_body)
            if not body:
                raise VideoExportError("Не удалось перевести текст поста.")
            text = f"{title}\n\n{body}"

        missing = [
            comment for comment in selection.comments if not comment.translated_body
        ]
        retried = (
            {
                comment.reddit_id: comment.translated_body
                for comment in self.comments.translate(missing)
            }
            if missing
            else {}
        )
        narration = [_Narration("r/AskReddit  ·  Вопрос", text, Voice.POST)]
        for number, comment in enumerate(selection.comments, start=1):
            translated = comment.translated_body or retried.get(comment.reddit_id)
            if not translated:
                raise VideoExportError(f"Не удалось перевести ответ №{number}.")
            label = f"Ответ {number}"
            if comment.author:
                label += f"  ·  u/{comment.author}"
            if comment.score is not None:
                label += f"  ·  рейтинг {comment.score}"
            narration.append(
                _Narration(label, translated, Voice.COMMENT, lead_in=transition)
            )
        if selection.outro:
            narration.append(
                _Narration(
                    "Твой ответ", selection.outro, Voice.POST, lead_in=_OUTRO_PAUSE
                )
            )
        return narration

    def _prepare_media(
        self,
        narration: list[_Narration],
        renderer: CardRenderer,
        speech: Path,
        progress: Callable[[str], None],
    ) -> list[CardTiming]:
        cards: list[CardTiming] = []
        with open_wave(str(speech), "wb") as track:
            track.setparams((1, SAMPLE_BYTES, SAMPLE_RATE, 0, "NONE", "not compressed"))
            for number, part in enumerate(narration, start=1):
                progress(f"Озвучиваем фрагмент {number}/{len(narration)}…")
                pages = list(renderer.paginate(part.label, part.text))
                if not pages:
                    raise VideoExportError("В переводе нет текста для озвучки.")
                lead_in = part.lead_in
                for page in pages:
                    path = speech.with_name(f"card-{len(cards):05d}.png")
                    renderer.render(page, path)
                    try:
                        audio = self.speech.synthesize(page.speech, part.voice)
                        pcm = self.ffmpeg.decode_speech(audio)
                    except VideoExportError as error:
                        raise VideoExportError(f"{part.label}. {error}") from None
                    track.writeframesraw(lead_in)
                    track.writeframesraw(pcm)
                    cards.append(
                        CardTiming(path, (len(lead_in) + len(pcm)) // SAMPLE_BYTES)
                    )
                    lead_in = b""
        return cards
