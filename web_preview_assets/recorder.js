class QuestionRecorder extends AudioWorkletProcessor {
  constructor() {
    super();
    this.samples = new Float32Array(Math.floor(sampleRate * 15));
    this.offset = 0;
    this.finished = false;
    this.port.onmessage = () => this.finish();
  }

  process(inputs) {
    const input = inputs[0][0];
    if (this.finished || !input) return true;
    const count = Math.min(input.length, this.samples.length - this.offset);
    this.samples.set(input.subarray(0, count), this.offset);
    this.offset += count;
    if (this.offset === this.samples.length) this.finish();
    return true;
  }

  finish() {
    if (this.finished) return;
    this.finished = true;
    const samples = this.samples.slice(0, this.offset);
    this.port.postMessage(samples, [samples.buffer]);
  }
}

registerProcessor("question-recorder", QuestionRecorder);
