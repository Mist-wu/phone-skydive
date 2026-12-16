class Capture extends AudioWorkletProcessor {
  constructor() {
    super()
    this.buffer = new Int16Array(960)
    this.index = 0
    this.phase = 0
    this.step = sampleRate / 48000
    this.previous = 0
  }
  process(inputs) {
    const data = inputs[0]?.[0]
    if (!data?.length) return true
    // Linear resampling also supports Mac audio devices running at 44.1 kHz.
    let t = this.phase
    while (t < data.length) {
      const i = Math.floor(t),
        first = i ? data[i - 1] : this.previous
      const v = first + (data[i] - first) * (t - i)
      this.buffer[this.index++] = Math.max(-32768, Math.min(32767, Math.round(v * 32768)))
      if (this.index === 960) {
        this.port.postMessage(this.buffer.buffer, [this.buffer.buffer])
        this.buffer = new Int16Array(960)
        this.index = 0
      }
      t += this.step
    }
    this.previous = data[data.length - 1]
    this.phase = t - data.length
    return true
  }
}
registerProcessor("mic", Capture)
