"""Windows push-to-talk interface for Aditya Rice Traders."""

import argparse
import ctypes
import json
import math
import os
import re
import subprocess
import tempfile
import wave
from array import array
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

from customer_reply import customer_reply
from document_search import SHOP_DOCUMENT, Evidence, ShopSearch, normalize


SPEECH_SCRIPT = Path(__file__).with_name("windows_speech.ps1")
MIN_CONFIDENCE = 0.55


@dataclass(frozen=True)
class VoiceTurn:
    status: str
    transcript: str
    reply: str
    source: str = ""
    evidence: tuple[Evidence, ...] = ()
    brand_confident: bool = True


def windows_speech(action: str, **request):
    process = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
         str(SPEECH_SCRIPT), action],
        input=json.dumps(request, ensure_ascii=True),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=45,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if process.returncode:
        detail = process.stderr.strip() or "Windows speech returned an error."
        raise RuntimeError(detail)
    if action == "recognize":
        return json.loads(process.stdout)
    return None


def has_audio(path: Path) -> bool:
    """Skip near-silent clips before calling the recognizer."""
    with wave.open(str(path), "rb") as audio:
        if audio.getsampwidth() != 2 or audio.getnchannels() != 1:
            raise ValueError("Use a 16-bit mono PCM WAV file.")
        frame_size = max(1, audio.getframerate() // 50)
        loud_frames = 0
        while chunk := audio.readframes(frame_size):
            samples = array("h", chunk)
            rms = math.sqrt(sum(sample * sample for sample in samples) / len(samples))
            if rms >= 100:
                loud_frames += 1
            if loud_frames >= 5:
                return True
    return False


def unclear_brand(recognition: dict, search: ShopSearch) -> bool:
    """Check the confidence of recognized brand words, including multiword brands."""
    tokens = [
        (token, word["confidence"])
        for word in recognition["words"]
        for token in normalize(word["text"]).split()
    ]
    for alias in search.aliases:
        parts = alias.split()
        for start in range(len(tokens) - len(parts) + 1):
            span = tokens[start:start + len(parts)]
            if [token for token, _ in span] == parts and any(
                confidence < MIN_CONFIDENCE for _, confidence in span
            ):
                return True
    return False


def voice_turn(
    path: Path, search: ShopSearch, *, rewrite_question: Callable[[str], str] | None = None
) -> VoiceTurn:
    if not has_audio(path):
        return VoiceTurn(
            "no_speech", "", "I didn't hear a question. Please hold the button and try again."
        )

    heard = windows_speech("recognize", path=str(path.resolve()))
    if not heard or not normalize(heard["text"]):
        return VoiceTurn("unclear", "", "I couldn't understand that. Could you say it again?")

    transcript = heard["text"]
    if heard["confidence"] < MIN_CONFIDENCE:
        return VoiceTurn("unclear", transcript, "I couldn't understand that. Could you say it again?")

    question = rewrite_question(transcript) if rewrite_question else transcript
    reply = customer_reply(question, search)
    uses_brand = reply.status == "clarify" or any(
        row.section == "Current rice catalog" for row in reply.evidence
    )
    brand_confident = not unclear_brand(heard, search)
    if uses_brand and not brand_confident:
        return VoiceTurn("unclear", transcript, "Could you repeat the rice brand name?")
    return VoiceTurn(reply.status, transcript, reply.text, reply.source, reply.evidence, brand_confident)


def speech_text(text: str) -> str:
    text = re.sub(r"₹(\d[\d,]*(?:\.\d+)?)", r"\1 rupees", text)
    text = re.sub(r"\b(\d{10})\b", lambda match: " ".join(match[1]), text)
    return text.replace(" km", " kilometers")


def speak(text: str) -> None:
    windows_speech("speak", text=speech_text(text))


class Microphone:
    """Capture a mono PCM clip using the Windows waveform audio driver."""

    def __init__(self):
        self.driver = ctypes.WinDLL("winmm")
        self.driver.mciSendStringW.argtypes = (
            ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p
        )
        self.driver.mciSendStringW.restype = ctypes.c_uint
        self.driver.mciGetErrorStringW.argtypes = (
            ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_uint
        )
        self.driver.mciGetErrorStringW.restype = ctypes.c_int
        self.open = False

    def command(self, command: str) -> None:
        error = self.driver.mciSendStringW(command, None, 0, None)
        if error:
            message = ctypes.create_unicode_buffer(256)
            self.driver.mciGetErrorStringW(error, message, len(message))
            raise RuntimeError(message.value or f"Windows microphone error {error}")

    def start(self) -> None:
        self.command("open new type waveaudio alias rice_mic")
        self.open = True
        try:
            self.command(
                "set rice_mic bitspersample 16 channels 1 samplespersec 16000 "
                "bytespersec 32000 alignment 2"
            )
            self.command("record rice_mic")
        except RuntimeError:
            self.close()
            raise

    def save(self, path: Path) -> None:
        self.command("stop rice_mic")
        self.command(f'save rice_mic "{path}"')

    def close(self) -> None:
        if self.open:
            self.open = False
            self.command("close rice_mic")


def launch(document: Path) -> None:
    import tkinter as tk
    from tkinter import ttk

    root = tk.Tk()
    root.title("Aditya Rice Traders")
    root.geometry("520x360")
    root.minsize(440, 330)
    frame = ttk.Frame(root, padding=24)
    frame.pack(fill="both", expand=True)
    status = tk.StringVar(value="Ready")
    transcript = tk.StringVar()
    reply = tk.StringVar()
    mic = Microphone()
    executor = ThreadPoolExecutor(max_workers=1)
    recording = False
    timer = None

    ttk.Label(frame, text="Rice shop voice assistant", font=("Segoe UI", 17, "bold")).pack(
        anchor="w", pady=(0, 12)
    )
    button = ttk.Button(frame, text="Hold to talk")
    button.pack(anchor="w")
    ttk.Label(frame, textvariable=status, wraplength=420).pack(anchor="w", pady=(12, 10))
    ttk.Label(frame, text="Heard", font=("Segoe UI", 10, "bold")).pack(anchor="w")
    ttk.Label(frame, textvariable=transcript, wraplength=420).pack(anchor="w", pady=(2, 10))
    ttk.Label(frame, text="Reply", font=("Segoe UI", 10, "bold")).pack(anchor="w")
    ttk.Label(frame, textvariable=reply, wraplength=420).pack(anchor="w", pady=(2, 0))

    def poll(future, finished):
        if not future.done():
            root.after(50, poll, future, finished)
            return
        try:
            finished(future.result())
        except (OSError, RuntimeError, ValueError, wave.Error, subprocess.SubprocessError) as error:
            status.set(f"Voice error: {error}")
            button.state(["!disabled"])

    def enable(_=None):
        status.set("Ready")
        button.state(["!disabled"])

    def show(turn: VoiceTurn):
        transcript.set(turn.transcript or "—")
        reply.set(turn.reply)
        status.set("Speaking")
        poll(executor.submit(speak, turn.reply), enable)

    def analyze(clip: Path) -> VoiceTurn:
        try:
            return voice_turn(clip, ShopSearch(document))
        finally:
            clip.unlink(missing_ok=True)

    def start(_event=None):
        nonlocal recording, timer
        if recording or button.instate(["disabled"]):
            return "break"
        try:
            mic.start()
        except RuntimeError as error:
            status.set(f"Microphone error: {error}")
            return "break"
        button.grab_set()
        recording = True
        status.set("Listening. Release to send.")
        transcript.set("")
        reply.set("")
        timer = root.after(15000, stop)
        return "break"

    def stop(_event=None):
        nonlocal recording, timer
        if not recording:
            return "break"
        recording = False
        button.grab_release()
        if timer is not None:
            root.after_cancel(timer)
            timer = None
        clip = None
        try:
            try:
                with tempfile.NamedTemporaryFile(prefix="rice_voice_", suffix=".wav") as empty:
                    clip = Path(empty.name)
                mic.save(clip)
            finally:
                mic.close()
        except (OSError, RuntimeError) as error:
            if clip is not None:
                clip.unlink(missing_ok=True)
            status.set(f"Microphone error: {error}")
            return "break"
        status.set("Processing…")
        button.state(["disabled"])
        poll(executor.submit(analyze, clip), show)
        return "break"

    def close():
        try:
            mic.close()
        finally:
            executor.shutdown(wait=False, cancel_futures=True)
            root.destroy()

    button.bind("<ButtonPress-1>", start)
    button.bind("<ButtonRelease-1>", stop)
    button.bind("<KeyPress-space>", start)
    button.bind("<KeyRelease-space>", stop)
    root.protocol("WM_DELETE_WINDOW", close)
    button.focus_set()
    root.mainloop()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--document", type=Path, default=SHOP_DOCUMENT)
    parser.add_argument("--wav", type=Path, help="Run a recorded question through the voice pipeline")
    parser.add_argument("--no-speak", action="store_true", help="Skip playback in WAV mode")
    parser.add_argument("--json", action="store_true", help="Show transcript and evidence in WAV mode")
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("This application uses Windows speech and microphone drivers.")
    if not args.wav:
        launch(args.document)
        return
    try:
        turn = voice_turn(args.wav, ShopSearch(args.document))
        print(json.dumps(asdict(turn), indent=2) if args.json else turn.reply)
        if not args.no_speak:
            speak(turn.reply)
    except (OSError, RuntimeError, ValueError, wave.Error, subprocess.SubprocessError) as error:
        parser.exit(2, f"Voice error: {error}\n")


if __name__ == "__main__":
    main()
