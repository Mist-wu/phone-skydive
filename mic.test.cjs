const { readFileSync } = require("node:fs")
const { runInNewContext } = require("node:vm")
const { test } = require("node:test")
const assert = require("node:assert/strict")
for (const sampleRate of [44100, 48000, 96000])
  test("Mic stream at " + sampleRate + " Hz", () => {
    let frames = 0,
      processor
    class AudioWorkletProcessor {
      port = {
        postMessage: (b) => {
          assert.equal(b.byteLength, 1920)
          frames++
        },
      }
    }
    runInNewContext(readFileSync(__dirname + "/mic.js", "utf8"), {
      sampleRate,
      AudioWorkletProcessor,
      registerProcessor: (name, Processor) => {
        processor = new Processor()
      },
    })
    for (let n = 0; n < sampleRate; n += 128)
      processor.process([[new Float32Array(Math.min(128, sampleRate - n)).fill(0.25)]])
    assert.equal(frames, 50)
  })
