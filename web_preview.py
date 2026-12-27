"""Run the rice shop assistant in a local browser."""

import argparse
import base64
import json
import os
import subprocess
import wave
from dataclasses import asdict
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile

from conversation import ConversationContext
from customer_reply import customer_reply
from document_search import SHOP_DOCUMENT, ShopSearch
from voice_assistant import VoiceTurn, speech_text, voice_turn, windows_speech


ASSETS = Path(__file__).with_name("web_preview_assets")
PAGES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/recorder.js": ("recorder.js", "text/javascript; charset=utf-8"),
}
MAX_REQUEST_BYTES = 700_000
RECORDING_RATE = 16_000
MAX_RECORDING_SECONDS = 15
SPEECH_ERRORS = (OSError, RuntimeError, subprocess.SubprocessError, wave.Error)


def recognize_recording(audio: bytes, search: ShopSearch, context: ConversationContext) -> VoiceTurn:
    with NamedTemporaryFile(suffix=".wav", delete_on_close=False) as clip:
        clip.write(audio)
        clip.close()
        try:
            with wave.open(clip.name, "rb") as recording:
                compatible = (
                    recording.getnchannels() == 1
                    and recording.getsampwidth() == 2
                    and recording.getframerate() == RECORDING_RATE
                    and recording.getnframes() <= RECORDING_RATE * MAX_RECORDING_SECONDS
                )
        except (EOFError, wave.Error) as error:
            raise ValueError("The recording could not be read. Please try again.") from error
        if not compatible:
            raise ValueError("Record a question that is 15 seconds or less.")
        return voice_turn(Path(clip.name), search, rewrite_question=lambda text: context.rewrite(text, search))


def reply_audio(text: str) -> str | None:
    try:
        with NamedTemporaryFile(suffix=".wav", delete_on_close=False) as clip:
            clip.close()
            windows_speech("render", path=clip.name, text=speech_text(text))
            return base64.b64encode(Path(clip.name).read_bytes()).decode("ascii")
    except SPEECH_ERRORS:
        return None


def answer(request: dict, search: ShopSearch) -> dict:
    state = request.get("context", {})
    if not isinstance(state, dict):
        raise ValueError("Invalid conversation context.")
    brand = state.get("brand")
    context = ConversationContext(
        brand if isinstance(brand, str) and brand in search.catalog else "",
        state.get("price_followup") is True,
    )
    if "question" in request:
        question = request["question"]
        if not isinstance(question, str) or not 1 <= len(question.strip()) <= 300:
            raise ValueError("Enter a question of 1 to 300 characters.")
        question = question.strip()
        reply = customer_reply(context.rewrite(question, search), search)
        turn = VoiceTurn(reply.status, question, reply.text, reply.source, reply.evidence)
    elif isinstance(request.get("audio"), str):
        wav = base64.b64decode(request["audio"], validate=True)
        turn = recognize_recording(wav, search, context)
    else:
        raise ValueError("Enter or record a question.")
    context.remember(turn, search)
    return {
        "transcript": turn.transcript,
        "reply": turn.reply,
        "status": turn.status,
        "context": asdict(context),
        "audio": reply_audio(turn.reply),
    }


class PreviewHandler(BaseHTTPRequestHandler):
    def __init__(self, *args, document: Path, **kwargs):
        self.document = document
        super().__init__(*args, **kwargs)

    def send_content(self, status: HTTPStatus, mime: str, content: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Permissions-Policy", "microphone=(self)")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; media-src 'self' data:; object-src 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(content)

    def send_json(self, status: HTTPStatus, data: dict) -> None:
        self.send_content(status, "application/json; charset=utf-8", json.dumps(data).encode())

    def allowed_host(self) -> bool:
        port = self.server.server_port
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (
            origin is None or origin in {f"http://{host}" for host in hosts}
        )

    def do_GET(self) -> None:
        if self.allowed_host() and self.path == "/favicon.ico":
            self.send_content(HTTPStatus.NO_CONTENT, "image/x-icon", b"")
            return
        if not self.allowed_host() or self.path not in PAGES:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        filename, mime = PAGES[self.path]
        self.send_content(HTTPStatus.OK, mime, (ASSETS / filename).read_bytes())

    def do_POST(self) -> None:
        if not self.allowed_host() or self.path != "/api/reply":
            self.send_json(HTTPStatus.NOT_FOUND, {"error": "Page not found."})
            return
        if self.headers.get_content_type() != "application/json":
            self.send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "Expected a JSON request."})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 1 <= size <= MAX_REQUEST_BYTES:
                raise ValueError("The question is empty or the recording is too large.")
            request = json.loads(self.rfile.read(size))
            if not isinstance(request, dict):
                raise ValueError("Invalid question.")
        except (ValueError, UnicodeError):
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "The question could not be read."})
            return

        try:
            search = ShopSearch(self.document)
        except (OSError, ValueError):
            self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "The shop information could not be loaded."})
            return
        try:
            result = answer(request, search)
        except ValueError as error:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
        except SPEECH_ERRORS:
            self.send_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {"error": "Windows speech is unavailable. You can still type a question."},
            )
        else:
            self.send_json(HTTPStatus.OK, result)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--document", type=Path, default=SHOP_DOCUMENT)
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("This preview uses the Windows speech engine.")
    try:
        ShopSearch(args.document)
        server = ThreadingHTTPServer(
            ("127.0.0.1", args.port), partial(PreviewHandler, document=args.document)
        )
    except (OSError, ValueError) as error:
        parser.error(str(error))
    with server:
        print(f"Open http://127.0.0.1:{server.server_port} to test the assistant.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
