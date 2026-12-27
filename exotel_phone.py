"""Exotel Voicebot bridge for the rice shop's document-grounded replies."""

import argparse
import asyncio
import base64
import binascii
import hmac
import json
import logging
import os
import re
import tempfile
import wave
from array import array
from collections import deque
from pathlib import Path

from tornado import web, websocket

from conversation import ConversationContext as CallContext
from document_search import SHOP_DOCUMENT, ShopSearch, normalize
from voice_assistant import VoiceTurn, speech_text, voice_turn, windows_speech


HELLO = (
    "Thank you for calling Aditya Rice Traders. I'm the automated assistant. "
    "Ask me about rice prices, shop hours, or delivery. To speak to staff, press zero."
)
HANDOFF = "I'll connect you to the shop staff now."
RETRY = "I didn't hear a question. Could you say it again? To speak to staff, press zero."
STAFF_REQUEST = re.compile(
    r"\b(?:(?:talk|speak|connect|transfer)\b.{0,35}\b(?:staff|human|person|agent|owner)"
    r"|(?:staff|human|agent) please)\b"
)


class Utterance:
    """Collect telephone PCM until the caller pauses or hits the turn limit."""

    def __init__(self, sample_rate: int):
        self.frame_bytes = sample_rate // 50 * 2
        self.reset()

    def reset(self) -> None:
        self.pre_roll = deque(maxlen=12)
        self.audio = bytearray()
        self.voiced = 0
        self.quiet = 0
        self.frames = 0

    def feed(self, frame: bytes) -> bytes | None:
        if len(frame) != self.frame_bytes:
            raise ValueError("Unexpected incoming audio frame size.")
        samples = array("h", frame)
        active = sum(sample * sample for sample in samples) >= len(samples) * 300**2
        self.frames += 1

        if not self.audio:
            self.pre_roll.append(frame)
            self.voiced = self.voiced + 1 if active else 0
            if self.voiced >= 3:
                self.audio.extend(b"".join(self.pre_roll))
            elif self.frames >= 400:
                return b""
            return None

        self.audio.extend(frame)
        self.quiet = 0 if active else self.quiet + 1
        if self.quiet >= 35 or len(self.audio) >= self.frame_bytes * 600:
            return bytes(self.audio)
        return None


def render_reply(reply: str, rate: int) -> bytes:
    with tempfile.NamedTemporaryFile(suffix=".wav", delete_on_close=False) as clip:
        clip.close()
        windows_speech("render", path=clip.name, text=speech_text(reply), sample_rate=rate)
        with wave.open(clip.name) as output:
            if (output.getframerate(), output.getnchannels(), output.getsampwidth()) != (rate, 1, 2):
                raise ValueError("Windows returned an unexpected telephone audio format.")
            return output.readframes(output.getnframes())


def recognizer_pcm(audio: bytes, input_rate: int) -> bytes:
    """Give Windows recognition the same 16 kHz format as push-to-talk."""
    if input_rate == 16000 or not audio:
        return audio
    samples = array("h", audio)
    output = array("h")
    for index in range(len(samples) * 16000 // input_rate):
        start, fraction = divmod(index * input_rate, 16000)
        left, right = samples[start], samples[min(start + 1, len(samples) - 1)]
        output.append((left * (16000 - fraction) + right * fraction) // 16000)
    return output.tobytes()


def answer_audio(
    audio: bytes, rate: int, document: Path, context: CallContext
) -> tuple[VoiceTurn, CallContext]:
    search = ShopSearch(document)
    with tempfile.NamedTemporaryFile(suffix=".wav", delete_on_close=False) as clip:
        clip.close()
        with wave.open(clip.name, "wb") as recording:
            recording.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            recording.writeframes(recognizer_pcm(audio, rate))
        turn = voice_turn(Path(clip.name), search, rewrite_question=lambda q: context.rewrite(q, search))
    updated = CallContext(context.brand, context.price_followup)
    updated.remember(turn, search)
    return turn, updated


class ExotelCall(websocket.WebSocketHandler):
    def initialize(self, document: Path, authorization: bytes) -> None:
        self.document = document
        self.authorization = authorization
        self.stream_id = ""
        self.rate = 0
        self.context = CallContext()
        self.task: asyncio.Task | None = None
        self.played: asyncio.Future | None = None
        self.marker = 0
        self.retries = 0
        self.transferring = False
        self.disconnected = False

    def prepare(self) -> None:
        incoming = self.request.headers.get("Authorization", "").encode("utf-8")
        if not hmac.compare_digest(incoming, self.authorization):
            self.set_header("WWW-Authenticate", 'Basic realm="Exotel voice stream"')
            raise web.HTTPError(401)

    def open(self) -> None:
        self.set_nodelay(True)

    def on_message(self, message: str | bytes) -> None:
        try:
            if not isinstance(message, str):
                raise ValueError("Expected a JSON text frame.")
            event = json.loads(message)
            if not isinstance(event, dict):
                raise ValueError("Expected a JSON object.")
            self.receive(event)
        except (KeyError, TypeError, ValueError, AttributeError, binascii.Error):
            self.close(1008, "Invalid voice stream frame")

    def receive(self, event: dict) -> None:
        kind = event.get("event")
        if kind == "start":
            if self.stream_id:
                raise ValueError("Duplicate stream start.")
            stream = event["start"]
            stream_id = stream.get("stream_sid") or event["stream_sid"]
            if not isinstance(stream_id, str) or not stream_id:
                raise ValueError("Missing stream ID.")
            rate = int(stream["media_format"]["sample_rate"])
            if rate not in (8000, 16000, 24000):
                raise ValueError("Unsupported telephone sample rate.")
            self.stream_id, self.rate = stream_id, rate
            self.utterance = Utterance(rate)
            self.start_turn(self.play, HELLO)
        elif kind == "stop":
            self.close()
        elif kind == "mark" and self.played and not self.played.done():
            if event["mark"]["name"] == str(self.marker):
                self.played.set_result(None)
        elif kind == "dtmf" and self.stream_id and event["dtmf"]["digit"] == "0":
            if not self.transferring:
                self.transferring = True
                if self.task:
                    self.task.cancel()
                self.start_turn(self.handoff, True)
        elif kind == "media" and self.stream_id and not self.task and not self.transferring:
            frame = base64.b64decode(event["media"]["payload"], validate=True)
            utterance = self.utterance.feed(frame)
            if utterance is not None:
                self.start_turn(self.answer, utterance)

    def start_turn(self, operation, *args) -> None:
        self.task = asyncio.create_task(self.run_turn(operation, *args))

    async def run_turn(self, operation, *args) -> None:
        try:
            await operation(*args)
        except (asyncio.CancelledError, websocket.WebSocketClosedError):
            pass
        except Exception as error:
            # Keep customer transcripts, caller numbers and audio out of server logs.
            logging.error("Voice turn failed (%s)", type(error).__name__)
            if not self.disconnected:
                try:
                    await self.send("stop")
                except websocket.WebSocketClosedError:
                    pass
                finally:
                    self.close()
        finally:
            if self.task is asyncio.current_task():
                self.utterance.reset()
                self.task = None

    async def send(self, kind: str, **payload) -> None:
        await self.write_message({"event": kind, "stream_sid": self.stream_id, **payload})

    async def play(self, text: str) -> None:
        audio = await asyncio.to_thread(render_reply, text, self.rate)
        chunk_size = self.rate // 5  # 100 ms of mono 16-bit PCM.
        for start in range(0, len(audio), chunk_size):
            chunk = audio[start:start + chunk_size]
            await self.send("media", media={"payload": base64.b64encode(chunk).decode("ascii")})
            if start + chunk_size < len(audio):
                await asyncio.sleep(0.1)
        self.marker += 1
        self.played = asyncio.get_running_loop().create_future()
        try:
            await self.send("mark", mark={"name": str(self.marker)})
            await asyncio.wait_for(self.played, timeout=10)
        finally:
            self.played = None

    async def answer(self, audio: bytes) -> None:
        if not audio:
            await self.retry(RETRY)
            return
        turn, updated = await asyncio.to_thread(
            answer_audio, audio, self.rate, self.document, self.context
        )
        if turn.status == "unclear" or turn.status == "no_speech":
            await self.retry(turn.reply)
            return
        if STAFF_REQUEST.search(normalize(turn.transcript)):
            self.transferring = True
            await self.handoff()
            return
        self.retries = 0
        self.context = updated
        await self.play(turn.reply)

    async def retry(self, prompt: str) -> None:
        self.retries += 1
        if self.retries >= 2:
            self.transferring = True
            await self.handoff()
        else:
            await self.play(prompt)

    async def handoff(self, interrupt: bool = False) -> None:
        if interrupt:
            await self.send("clear")
        await self.play(HANDOFF)
        # The following Connect applet owns the staff leg when this stream ends.
        await self.send("stop")

    def on_close(self) -> None:
        self.disconnected = True
        if self.task:
            self.task.cancel()


class Health(web.RequestHandler):
    def get(self) -> None:
        self.write({"status": "ok"})


def make_app(document: Path, password: str) -> web.Application:
    token = base64.b64encode(f"exotel:{password}".encode("utf-8"))
    return web.Application(
        [
            (r"/exotel", ExotelCall, {"document": document, "authorization": b"Basic " + token}),
            (r"/health", Health),
        ],
        websocket_max_message_size=8192,
        websocket_ping_interval=20,
        websocket_ping_timeout=20,
    )


async def serve(document: Path, password: str, port: int) -> None:
    make_app(document, password).listen(port, address="127.0.0.1")
    logging.info("Exotel bridge listening on localhost:%s", port)
    await asyncio.Event().wait()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--document", type=Path, default=SHOP_DOCUMENT)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    password = os.environ.get("EXOTEL_STREAM_PASSWORD", "")
    if len(password) < 24:
        parser.error("Set EXOTEL_STREAM_PASSWORD to a random secret of at least 24 characters.")
    if os.name != "nt":
        parser.error("This pilot uses the installed Windows speech engine.")
    try:
        ShopSearch(args.document)
    except (OSError, ValueError) as error:
        parser.error(f"Could not read the shop document: {error}")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        asyncio.run(serve(args.document, password, args.port))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
