import React, { useRef, useState } from "react";

export default function WhisperMic() {
  const [recording, setRecording] = useState(false);
  const [busy, setBusy] = useState(false);
  const [hint, setHint] = useState("");
  const mediaRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<BlobPart[]>([]);
  const timeoutRef = useRef<number | null>(null);

  function setBusyWithTimeout() {
    setBusy(true);
    setHint("Transcribing…");
    if (timeoutRef.current) window.clearTimeout(timeoutRef.current);
    timeoutRef.current = window.setTimeout(() => {
      clearBusy();
      alert("Transcription timed out. Check server logs.");
    }, 120_000);
  }
  function clearBusy() {
    setBusy(false);
    if (timeoutRef.current) window.clearTimeout(timeoutRef.current);
    timeoutRef.current = null;
  }

  function injectTranscript(text: string) {
    if (!text) return;
    window.dispatchEvent(new CustomEvent("argon:transcript", { detail: text }));
    const ta =
      (document.querySelector("textarea[placeholder*='Ask']") as HTMLTextAreaElement) ||
      (document.querySelector("textarea") as HTMLTextAreaElement) ||
      (document.querySelector("input[type='text']") as HTMLInputElement);
    if (ta) {
      (ta as HTMLTextAreaElement | HTMLInputElement).value = text;
      ta.dispatchEvent(new Event("input", { bubbles: true }));
      ta.focus();
    }
  }

  async function start() {
    if (recording || busy) return;
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const rec = new MediaRecorder(stream, { mimeType: "audio/webm" });
    chunksRef.current = [];
    rec.ondataavailable = (ev) => ev.data && chunksRef.current.push(ev.data);
    rec.onstop = async () => {
      setRecording(false);
      setBusyWithTimeout();
      try {
        if (!chunksRef.current.length) throw new Error("No audio captured");
        const blob = new Blob(chunksRef.current, { type: "audio/webm" });
        const fd = new FormData();
        fd.append("audio", blob, "clip.webm");

        const res = await fetch("/whisper/transcribe", { method: "POST", body: fd });
        const j = await res.json().catch(() => ({} as any));
        if (!res.ok || (!j?.ok && !j?.text)) throw new Error(j?.error || res.statusText);

        injectTranscript(String(j.text || ""));
        setHint(j.device ? `Transcribed on ${j.device}${j.compute ? ` (${j.compute})` : ""}` : "");
      } catch (e: any) {
        alert("Whisper failed: " + (e?.message || e));
      } finally {
        clearBusy();
        stream.getTracks().forEach((t) => t.stop());
      }
    };
    mediaRef.current = rec;
    rec.start();
    setRecording(true);
    setHint("Recording… click to stop");
  }

  function stop() {
    if (mediaRef.current && recording) {
      try { mediaRef.current.stop(); } catch {}
    } else if (busy) {
      clearBusy();
    }
  }

  return (
    <div className="flex items-center gap-2">
      <button
        title={recording ? "Stop recording" : "Record (faster-whisper)"}
        onClick={recording ? stop : start}
        className={`rounded-full px-4 py-2 text-sm ${busy ? "opacity-60" : ""}`}
        disabled={busy}
      >
        {busy ? "Transcribing…" : recording ? "Stop" : "🎙️"}
      </button>
      {hint && <span className="text-xs opacity-70">{hint}</span>}
    </div>
  );
}
