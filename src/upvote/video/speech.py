from base64 import b64decode
from binascii import Error as Base64Error
from enum import StrEnum
from json import loads

from openai import OpenAI, OpenAIError

from upvote.video import VideoExportError

TTS_MODEL = "elevenlabs/eleven-v4"


class Voice(StrEnum):
    POST = "gOupLcAkjEnguROwi4oS"  # Darian
    COMMENT = "OZ0L6eISlOejga3XjDFt"  # Talia


class PolzaSpeech:
    def __init__(self, client: OpenAI) -> None:
        self.client = client

    def synthesize(self, text: str, voice: Voice) -> bytes:
        try:
            response = self.client.audio.speech.with_raw_response.create(
                model=TTS_MODEL,
                input=text,
                voice=voice,
                response_format="mp3",
                extra_headers={"Accept": "application/json"},
            )
        except OpenAIError as error:
            status = getattr(error, "status_code", None)
            details = f" (HTTP {status})" if isinstance(status, int) else ""
            raise VideoExportError(
                f"Polza не смогла озвучить текст{details}."
            ) from None

        content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
        try:
            if content_type == "application/json":
                audio = b64decode(loads(response.content)["audio"], validate=True)
            elif (
                content_type.startswith("audio/")
                or content_type == "application/octet-stream"
            ):
                audio = response.content
            else:
                raise ValueError
            if not audio:
                raise ValueError
        except Base64Error, KeyError, TypeError, ValueError:
            raise VideoExportError("Polza вернула некорректное аудио.") from None
        return audio
