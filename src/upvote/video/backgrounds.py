from pathlib import Path

from upvote.video import VideoExportError

_VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm"}


def list_backgrounds(directory: Path) -> list[Path]:
    try:
        return sorted(
            (
                path
                for path in directory.iterdir()
                if path.suffix.lower() in _VIDEO_SUFFIXES and path.is_file()
            ),
            key=lambda path: (path.name.casefold(), path.name),
        )
    except FileNotFoundError:
        return []
    except OSError:
        raise VideoExportError(
            f"Не удалось прочитать папку с фонами {directory}."
        ) from None
