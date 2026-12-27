"use strict";

const mic = document.getElementById("mic");
const form = document.getElementById("question-form");
const question = document.getElementById("question");
const send = document.getElementById("send");
const statusLine = document.getElementById("status");
const answerArea = document.getElementById("answer-area");
const transcript = document.getElementById("transcript");
const reply = document.getElementById("reply");
const play = document.getElementById("play");
const suggestions = [...document.querySelectorAll("[data-question]")];

let context = {};
let phase = "ready";
let recorder = null;
let playback = null;

function setPhase(next, message) {
  phase = next;
  statusLine.textContent = message;
  const recording = phase === "recording";
  mic.textContent = recording ? "Stop and send" : "Start recording";
  mic.setAttribute("aria-pressed", recording ? "true" : "false");
  mic.disabled = phase !== "ready" && !recording;
  question.disabled = phase !== "ready";
  send.disabled = phase !== "ready";
  suggestions.forEach(button => { button.disabled = phase !== "ready"; });
}

async function playReply() {
  if (!playback || phase !== "ready") return;
  try {
    playback.currentTime = 0;
    await playback.play();
    if (phase === "ready") statusLine.textContent = "Playing reply";
  } catch {
    if (phase === "ready") statusLine.textContent = "Reply ready. Use Play reply to listen.";
  }
}

function clearPlayback() {
  if (playback) playback.pause();
  playback = null;
  play.hidden = true;
}

async function ask(payload) {
  clearPlayback();
  setPhase("waiting", "Getting your reply…");
  try {
    const response = await fetch("/api/reply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...payload, context })
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Could not get a reply.");
    context = result.context;
    transcript.hidden = !result.transcript;
    transcript.textContent = result.transcript ? `You asked: ${result.transcript}` : "";
    reply.textContent = result.reply;
    answerArea.hidden = false;

    if (result.audio) {
      playback = new Audio(`data:audio/wav;base64,${result.audio}`);
      playback.addEventListener("ended", () => {
        if (phase === "ready") statusLine.textContent = "Ready";
      });
      play.hidden = false;
      setPhase("ready", "Reply ready");
      await playReply();
    } else {
      setPhase("ready", "Reply ready. Audio is unavailable.");
    }
  } catch (error) {
    setPhase("ready", error.message || "Could not get a reply.");
  }
}

async function wavData(samples, originalRate) {
  const rate = 16000;
  if (samples.length && originalRate !== rate) {
    const count = Math.ceil(samples.length * rate / originalRate);
    const offline = new OfflineAudioContext(1, count, rate);
    const original = offline.createBuffer(1, samples.length, originalRate);
    original.copyToChannel(samples, 0);
    const source = offline.createBufferSource();
    source.buffer = original;
    source.connect(offline.destination);
    source.start();
    samples = (await offline.startRendering()).getChannelData(0);
  }

  const length = Math.min(samples.length, rate * 15);
  const data = new DataView(new ArrayBuffer(44 + length * 2));
  for (const [offset, tag] of [[0, "RIFF"], [8, "WAVE"], [12, "fmt "], [36, "data"]]) {
    for (let index = 0; index < tag.length; index++) {
      data.setUint8(offset + index, tag.charCodeAt(index));
    }
  }
  data.setUint32(4, data.byteLength - 8, true);
  data.setUint32(16, 16, true);
  data.setUint16(20, 1, true);
  data.setUint16(22, 1, true);
  data.setUint32(24, rate, true);
  data.setUint32(28, rate * 2, true);
  data.setUint16(32, 2, true);
  data.setUint16(34, 16, true);
  data.setUint32(40, length * 2, true);
  for (let index = 0; index < length; index++) {
    const value = Math.max(-1, Math.min(1, samples[index]));
    data.setInt16(44 + index * 2, Math.round(value * (value < 0 ? 32768 : 32767)), true);
  }

  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(",", 2)[1]);
    reader.onerror = () => reject(new Error("Could not read the recording."));
    reader.readAsDataURL(new Blob([data], { type: "audio/wav" }));
  });
}

async function releaseRecording() {
  if (!recorder) return;
  const recording = recorder;
  recorder = null;
  recording.stream?.getTracks().forEach(track => track.stop());
  await recording.audioContext.close().catch(() => {});
}

async function startRecording() {
  if (!navigator.mediaDevices?.getUserMedia || !window.AudioContext || !window.AudioWorkletNode) {
    statusLine.textContent = "Microphone recording is unavailable. Open this preview in Chrome or Edge, or type a question.";
    return;
  }
  clearPlayback();
  setPhase("starting", "Waiting for microphone…");
  try {
    const audioContext = new AudioContext();
    recorder = { audioContext };
    await audioContext.resume();
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false
      }
    });
    recorder.stream = stream;
    await audioContext.audioWorklet.addModule("/recorder.js");
    const node = new AudioWorkletNode(audioContext, "question-recorder");
    recorder.node = node;
    node.port.onmessage = async ({ data }) => {
      setPhase("waiting", "Reading your recording…");
      try {
        await releaseRecording();
        await ask({ audio: await wavData(data, audioContext.sampleRate) });
      } catch {
        setPhase("ready", "Could not read the recording. Please try again.");
      }
    };
    audioContext.createMediaStreamSource(stream).connect(node).connect(audioContext.destination);
    setPhase("recording", "Listening for up to 15 seconds.");
  } catch (error) {
    await releaseRecording();
    const denied = ["NotAllowedError", "PermissionDeniedError"].includes(error.name);
    setPhase("ready", denied
      ? "Microphone permission was denied. Allow it in your browser, or type a question."
      : "Could not start the microphone. Check that one is connected, or type a question.");
  }
}

mic.addEventListener("click", () => {
  if (phase === "ready") {
    void startRecording();
  } else if (phase === "recording") {
    setPhase("waiting", "Reading your recording…");
    recorder.node.port.postMessage("stop");
  }
});
play.addEventListener("click", playReply);
form.addEventListener("submit", event => {
  event.preventDefault();
  if (phase === "ready" && question.value.trim()) {
    const text = question.value.trim();
    question.value = "";
    void ask({ question: text });
  }
});
suggestions.forEach(button => button.addEventListener("click", () => {
  if (phase === "ready") void ask({ question: button.dataset.question });
}));
window.addEventListener("pagehide", () => { void releaseRecording(); });
