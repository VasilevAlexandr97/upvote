import json
from base64 import b64encode
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from unittest.mock import Mock, call
from wave import open as open_wave

import httpx2
import pytest
from openai import OpenAI
from PIL import Image

from upvote.comments import RedditComment
from upvote.config import VideoConfig
from upvote.posts import RedditPost
from upvote.translation import PolzaCommentTranslator, PolzaTitleTranslator
from upvote.video import VideoExportError
from upvote.video.backgrounds import list_backgrounds
from upvote.video.cards import CardRenderer
from upvote.video.export import VideoExporter, VideoSelection
from upvote.video.ffmpeg import SAMPLE_RATE, CardTiming, FFmpeg
from upvote.video.speech import TTS_MODEL, PolzaSpeech, Voice

POST = RedditPost(
    "Original question",
    "https://www.reddit.com/r/AskReddit/comments/abc/",
    2,
    "Заголовок вопроса?",
)
SPEECH_PCM = b"\x05\x00" * (SAMPLE_RATE // 10)
WHOOP_PCM = b"\x40\x01" * (SAMPLE_RATE // 10)


@dataclass(frozen=True)
class ExportHarness:
    video: VideoExporter
    titles: Mock
    comments: Mock
    speech: Mock
    ffmpeg: Mock


@pytest.fixture
def exporter(tmp_path: Path) -> ExportHarness:
    ffmpeg = Mock(spec=FFmpeg)
    ffmpeg.decode_speech.return_value = SPEECH_PCM
    ffmpeg.decode_transition.return_value = WHOOP_PCM
    speech = Mock(spec=PolzaSpeech)
    speech.synthesize.return_value = b"audio"
    titles = Mock(spec=PolzaTitleTranslator)
    comments = Mock(spec=PolzaCommentTranslator)
    return ExportHarness(
        VideoExporter(
            VideoConfig(output_dir=tmp_path / "videos"),
            titles,
            comments,
            speech,
            ffmpeg,
        ),
        titles,
        comments,
        speech,
        ffmpeg,
    )


def test_backgrounds_are_sorted_and_only_include_video_files(tmp_path: Path) -> None:
    names = ("2.mp4", "1.MOV", "a.webm", "note.txt")
    for name in names:
        (tmp_path / name).touch()
    (tmp_path / "directory.mkv").mkdir()

    assert list_backgrounds(tmp_path) == [
        tmp_path / name for name in ("1.MOV", "2.mp4", "a.webm")
    ]
    assert list_backgrounds(tmp_path / "missing") == []


def test_card_pagination_preserves_paragraph_text_and_long_tokens(
    tmp_path: Path,
) -> None:
    renderer = CardRenderer("DejaVuSans.ttf")
    text = (
        "Первое предложение. Второе предложение.\n\n" + "Длинный русский ответ. " * 70
    )
    pages = list(renderer.paginate("Комментарий", text))
    assert len(pages) > 2
    assert " ".join(" ".join(page.speech.split()) for page in pages) == " ".join(
        text.split()
    )
    assert all(1 <= len(page.lines) <= 12 for page in pages)

    unbroken = "ё" * 6000
    assert (
        "".join(page.speech for page in renderer.paginate("Ответ", unbroken))
        == unbroken
    )

    card = tmp_path / "card.png"
    renderer.render(pages[0], card)
    with Image.open(card) as image:
        assert image.mode == "RGBA"
        assert image.getpixel((0, 0)) == (0, 0, 0, 0)
        assert image.getbbox() is not None


def test_export_reuses_translations_and_uses_matching_voice_for_each_card(
    exporter: ExportHarness, tmp_path: Path
) -> None:
    first = RedditComment("first", "Original first", "reader", "Перевод первого.", 0)
    second = RedditComment("second", "Original second", "other", score=-1)
    selection = VideoSelection(POST, "Post body", (second, first))
    background = tmp_path / "background.mp4"
    exporter.comments.translate_post_body.return_value = "Текст вопроса."
    exporter.comments.translate.return_value = [
        replace(second, translated_body="Перевод второго.")
    ]

    def render(
        source: Path, speech: Path, cards: Sequence[CardTiming], output: Path
    ) -> None:
        assert source == background
        assert all(card.path.exists() for card in cards)
        assert [card.samples for card in cards] == [4_800, 9_600, 9_600]
        with open_wave(str(speech), "rb") as track:
            assert track.getframerate() == SAMPLE_RATE
            assert track.getnchannels() == 1
            assert track.readframes(track.getnframes()) == (
                SPEECH_PCM + (WHOOP_PCM + SPEECH_PCM) * 2
            )
        output.write_bytes(b"video")

    exporter.ffmpeg.render.side_effect = render
    output = exporter.video.export(selection, background, Mock())

    exporter.titles.translate.assert_not_called()
    exporter.comments.translate.assert_called_once_with([second])
    assert exporter.speech.synthesize.call_args_list == [
        call("Заголовок вопроса?\n\nТекст вопроса.", Voice.POST),
        call("Перевод второго.", Voice.COMMENT),
        call("Перевод первого.", Voice.COMMENT),
    ]
    assert output.name.startswith("abc-")
    assert output.read_bytes() == b"video"
    assert list(output.parent.iterdir()) == [output]


def test_export_adds_whoop_once_for_a_multipage_answer_and_reads_outro(
    exporter: ExportHarness, tmp_path: Path
) -> None:
    comment = RedditComment(
        "first", "Original", translated_body="Длинный русский ответ. " * 40
    )
    outro = "Как бы звучал твой ответ?"
    selection = VideoSelection(POST, None, (comment,), outro=outro)

    def render(
        _source: Path, speech: Path, cards: Sequence[CardTiming], output: Path
    ) -> None:
        assert len(cards) >= 4
        assert cards[0].samples == 4_800
        assert cards[1].samples == 9_600
        assert all(card.samples == 4_800 for card in cards[2:-1])
        assert cards[-1].samples == 16_800
        with open_wave(str(speech), "rb") as track:
            assert track.readframes(track.getnframes()) == (
                SPEECH_PCM
                + WHOOP_PCM
                + SPEECH_PCM * (len(cards) - 2)
                + bytes(24_000)
                + SPEECH_PCM
            )
        output.write_bytes(b"video")

    exporter.ffmpeg.render.side_effect = render
    exporter.video.export(selection, tmp_path / "background.mp4", Mock())
    exporter.ffmpeg.decode_transition.assert_called_once_with(
        Path("assets/audio/whoop.mp3")
    )
    exporter.speech.synthesize.assert_called_with(outro, Voice.POST)


def test_export_checks_transition_sound_before_translation_and_speech(
    exporter: ExportHarness, tmp_path: Path
) -> None:
    exporter.ffmpeg.decode_transition.side_effect = VideoExportError("Звук недоступен.")
    selection = VideoSelection(POST, None, (RedditComment("c1", "Original"),))
    with pytest.raises(VideoExportError, match="Звук недоступен"):
        exporter.video.export(selection, tmp_path / "background.mp4", Mock())
    exporter.comments.translate.assert_not_called()
    exporter.speech.synthesize.assert_not_called()


def test_export_stops_before_tts_when_a_comment_translation_is_missing(
    exporter: ExportHarness, tmp_path: Path
) -> None:
    comment = RedditComment("first", "Original")
    exporter.comments.translate.return_value = [comment]

    with pytest.raises(VideoExportError, match="Не удалось перевести ответ №1"):
        exporter.video.export(
            VideoSelection(POST, None, (comment,)), tmp_path / "background.mp4", Mock()
        )

    exporter.speech.synthesize.assert_not_called()
    assert list(exporter.video.config.output_dir.iterdir()) == []


def test_export_cleans_up_after_failed_ffmpeg(
    exporter: ExportHarness, tmp_path: Path
) -> None:
    comment = RedditComment("first", "Original", translated_body="Перевод.")

    def render(
        _source: Path, _speech: Path, _cards: Sequence[CardTiming], output: Path
    ) -> None:
        output.write_bytes(b"partial video")
        raise VideoExportError("FFmpeg не смог собрать MP4.")

    exporter.ffmpeg.render.side_effect = render
    with pytest.raises(VideoExportError, match="FFmpeg"):
        exporter.video.export(
            VideoSelection(POST, None, (comment,)), tmp_path / "background.mp4", Mock()
        )
    assert list(exporter.video.config.output_dir.iterdir()) == []


@pytest.mark.parametrize("binary_response", [False, True])
def test_polza_speech_reads_audio_and_sends_the_selected_voice(
    binary_response: bool,
) -> None:
    def send(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path == "/api/v1/audio/speech"
        assert json.loads(request.content) == {
            "model": TTS_MODEL,
            "input": "Русский текст.",
            "voice": Voice.COMMENT,
            "response_format": "mp3",
        }
        if binary_response:
            return httpx2.Response(
                200, headers={"Content-Type": "audio/mpeg"}, content=b"audio"
            )
        return httpx2.Response(200, json={"audio": b64encode(b"audio").decode()})

    with OpenAI(
        base_url="https://polza.example/api/v1",
        api_key="test-key",
        http_client=httpx2.Client(transport=httpx2.MockTransport(send)),
        max_retries=0,
    ) as client:
        assert (
            PolzaSpeech(client).synthesize("Русский текст.", Voice.COMMENT) == b"audio"
        )
