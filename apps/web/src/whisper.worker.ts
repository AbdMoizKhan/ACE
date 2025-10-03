import { pipeline, env } from "@xenova/transformers";

env.allowLocalModels = true;
env.backends.onnx.wasm.numThreads = 1;

let asr: any | null = null;

async function ensureModel(modelId: string) {
  if (asr) return;
  const id = modelId || "Xenova/whisper-small";
  asr = await pipeline("automatic-speech-recognition", id, { quantized: true });
  (self as any).postMessage({ type: "ready" });
}

self.onmessage = async (e: MessageEvent) => {
  const msg = e.data || {};
  try {
    if (msg.type === "INIT") {
      await ensureModel(msg.modelId);
      return;
    }
    if (msg.type === "TRANSCRIBE") {
      await ensureModel(msg.modelId);
      const blob = new Blob([msg.audio as ArrayBuffer], { type: msg.mime || "audio/webm" });
      const result = await asr(blob, {
        chunk_length_s: 30,
        stride_length_s: 5,
        return_timestamps: false,
      });
      (self as any).postMessage({ type: "result", text: String(result?.text || "").trim() });
      return;
    }
  } catch (err: any) {
    (self as any).postMessage({ type: "error", error: String(err?.message || err) });
  }
};
