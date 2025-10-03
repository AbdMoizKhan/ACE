import React, { useEffect, useRef, useState } from "react";

const WhisperPane: React.FC = () => {
  const [recording, setRecording] = useState(false);
  const [transcript, setTranscript] = useState("");
  const mediaRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<BlobPart[]>([]);

  useEffect(() => () => { try { if (mediaRef.current && mediaRef.current.state !== "inactive") mediaRef.current.stop(); } catch {} }, []);

  function pickMime(): string | undefined {
    const cands = ["audio/webm;codecs=opus", "audio/webm"];
    for (const c of cands) {
      if ((window as any).MediaRecorder?.isTypeSupported?.(c)) return c;
    }
    return undefined;
  }

  async function start() {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const rec = new MediaRecorder(stream, { mimeType: pickMime() });
      chunksRef.current = [];
      rec.ondataavailable = (e) => { if (e.data?.size) chunksRef.current.push(e.data); };
      rec.onstop = async () => {
        try {
          const blob = new Blob(chunksRef.current, { type: rec.mimeType || "audio/webm" });
          const form = new FormData(); form.append("file", blob, "mic.webm");
          const res = await fetch("/whisper/transcribe", { method: "POST", body: form });
          const j = await res.json();
          if (res.ok && j?.ok) setTranscript(String(j.text || ""));
          else throw new Error(String(j?.error || `whisper ${res.status}`));
        } catch (e: any) {
          setTranscript(`⛔ ${e?.message || String(e)}`);
        } finally {
          stream.getTracks().forEach((t) => t.stop());
          mediaRef.current = null;
          setRecording(false);
        }
      };
      mediaRef.current = rec; rec.start(); setRecording(true);
    } catch (err: any) {
      setTranscript(`Mic access failed: ${err?.message || err}`);
    }
  }

  function stop() { try { mediaRef.current?.stop(); } catch {} }

  return (
    <div className="grid gap-3">
      <div className="flex gap-2">
        <button className="border rounded px-3 py-1" onClick={start} disabled={recording}>Start Mic</button>
        <button className="border rounded px-3 py-1" onClick={stop} disabled={!recording}>Stop &amp; Transcribe</button>
      </div>
      <div>
        <div className="text-sm font-semibold mb-1">Transcript</div>
        <div className="border rounded p-2 min-h-10 whitespace-pre-wrap">{transcript || <span className="opacity-60">—</span>}</div>
      </div>
    </div>
  );
};

export default WhisperPane;
