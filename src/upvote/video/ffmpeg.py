from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired, run
from typing import Protocol

from upvote.video import VideoExportError

SAMPLE_RATE = 48_000
SAMPLE_BYTES = 2
FRAME_RATE = 30


class CommandRunner(Protocol):
    def __call__(
        self,
        args: list[str],
        *,
        input: bytes | None,
        capture_output: bool,
        timeout: float | None,
    ) -> CompletedProcess[bytes]: ...


@dataclass(frozen=True)
class CardTiming:
    path: Path
    samples: int


class FFmpeg:
    def __init__(self, runner: CommandRunner = run) -> None:
        self.runner = runner

    def check_background(self, path: Path) -> None:
        error = f"Не удалось прочитать фоновое видео {path.name}."
        video = self._run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "V:0",
                "-show_entries",
                "stream=index",
                "-of",
                "csv=p=0",
                str(path),
            ],
            error,
            timeout=15,
        )
        if not video.strip():
            raise VideoExportError(error)
        self._run(["ffmpeg", "-version"], "Не удалось запустить FFmpeg.", timeout=10)

    def decode_speech(self, audio: bytes) -> bytes:
        return self._decode_audio(
            "pipe:0", "Не удалось прочитать аудио от Polza.", audio=audio
        )

    def decode_transition(self, path: Path) -> bytes:
        return self._decode_audio(
            str(path.resolve()), f"Не удалось прочитать звук перехода из {path}."
        )

    def _decode_audio(
        self, source: str, error: str, *, audio: bytes | None = None
    ) -> bytes:
        pcm = self._run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-i",
                source,
                "-vn",
                "-ac",
                "1",
                "-ar",
                str(SAMPLE_RATE),
                "-f",
                "s16le",
                "pipe:1",
            ],
            error,
            audio=audio,
            timeout=30,
        )
        if not pcm or len(pcm) % SAMPLE_BYTES:
            raise VideoExportError(error)
        return pcm

    def render(
        self, background: Path, speech: Path, cards: Sequence[CardTiming], output: Path
    ) -> None:
        manifest = output.with_name("cards.ffconcat")
        entries = ["ffconcat version 1.0"]
        for card in cards:
            entries.extend(
                (
                    f"file {card.path.name}",
                    f"option framerate {FRAME_RATE}",
                    f"duration {card.samples / SAMPLE_RATE:.8f}",
                )
            )
        manifest.write_text("\n".join(entries) + "\n", encoding="ascii")

        filters = (
            "[0:V:0]setpts=PTS-STARTPTS,"
            "scale=w='ceil(max(1080,1920*dar)/2)*2':"
            "h='ceil(max(1920,1080/dar)/2)*2',setsar=1,"
            f"crop=1080:1920,fps={FRAME_RATE}[background];"
            "[background][1:v]overlay=(W-w)/2:(H-h)/2:repeatlast=1[video]"
        )
        total_samples = sum(card.samples for card in cards)
        self._run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-stream_loop",
                "-1",
                "-i",
                str(background),
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(manifest),
                "-i",
                str(speech),
                "-filter_complex_threads",
                "2",
                "-filter_complex",
                filters,
                "-map",
                "[video]",
                "-map",
                "2:a:0",
                "-c:v",
                "libx264",
                "-threads:v",
                "4",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-movflags",
                "+faststart",
                "-t",
                f"{total_samples / SAMPLE_RATE:.8f}",
                str(output),
            ],
            "FFmpeg не смог собрать MP4.",
        )

    def _run(
        self,
        command: list[str],
        error: str,
        *,
        audio: bytes | None = None,
        timeout: float | None = None,
    ) -> bytes:
        try:
            result = self.runner(
                command, input=audio, capture_output=True, timeout=timeout
            )
        except FileNotFoundError:
            raise VideoExportError(f"Не найдена программа {command[0]}.") from None
        except OSError, TimeoutExpired:
            raise VideoExportError(error) from None
        if result.returncode:
            raise VideoExportError(error)
        return result.stdout
