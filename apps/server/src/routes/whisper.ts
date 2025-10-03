// apps/server/src/routes/whisper.ts
import type { FastifyInstance, FastifyReply, FastifyRequest } from "fastify";
import { createWriteStream, promises as fsp } from "node:fs";
import path from "node:path";
import { tmpdir } from "node:os";
import { randomUUID } from "node:crypto";
import { spawn, spawnSync } from "node:child_process";
import { pipeline } from "node:stream";
import { promisify } from "node:util";
import { createRequire } from "node:module";
import fs from "node:fs";

const pump = promisify(pipeline);

// Prefer the project venv's python if present
const CWD = process.cwd();
// Try venv in apps/server, then venv in project root, else fallback to "python"
const VENV_LOCAL = path.resolve(CWD, ".venv", "Scripts", "python.exe");
const VENV_ROOT  = path.resolve(CWD, "..", "..", ".venv", "Scripts", "python.exe");

const PYTHON_BIN =
  process.env.PYTHON_BIN
  || (fs.existsSync(VENV_LOCAL) ? VENV_LOCAL
     : fs.existsSync(VENV_ROOT) ? VENV_ROOT
     : "python");

// Use auto for model/compute (handled by our wrapper), and lock device to CUDA
const WHISPER_MODEL   = process.env.WHISPER_MODEL   || "auto";        // wrapper decides small vs medium
const WHISPER_COMPUTE = process.env.WHISPER_COMPUTE || "auto";        // wrapper picks int8_float16 on RTX
const WHISPER_DEVICE  = process.env.WHISPER_DEVICE  || "cuda";        // show CUDA (not auto) in diag

const require = createRequire(import.meta.url);

// Resolve script whether we run from project root OR apps/server
function getTranscribeScript(): string {
  const CWD = process.cwd();

  // When started inside apps/server:
  const p1 = path.resolve(CWD, "python", "whisper_transcribe.py");
  // When started from project root:
  const p2 = path.resolve(CWD, "apps", "server", "python", "whisper_transcribe.py");
  // Legacy fallback:
  const legacy = path.resolve(CWD, "scripts", "transcribe.py");

  if (fs.existsSync(p1)) return p1;
  if (fs.existsSync(p2)) return p2;
  return legacy;
}

function resolveFfmpeg(): { bin: string | null } {
  try {
    const ff = require("ffmpeg-static") as string;
    if (ff && ff.length) return { bin: ff };
  } catch {}
  const bin = process.platform === "win32" ? "ffmpeg.exe" : "ffmpeg";
  const probe = spawnSync(bin, ["-version"], { stdio: "ignore" });
  if (probe.status === 0) return { bin };
  return { bin: null };
}

async function convertToMonoWav(inputPath: string): Promise<string> {
  const { bin } = resolveFfmpeg();
  if (!bin) throw new Error("ffmpeg not available (install system ffmpeg or keep `ffmpeg-static`).");
  const out = path.join(tmpdir(), `whisper-${randomUUID()}.wav`);
  await new Promise<void>((resolve, reject) => {
    const p = spawn(bin, ["-y", "-i", inputPath, "-ar", "16000", "-ac", "1", "-f", "wav", out]);
    let err = "";
    p.stderr.on("data", (d) => (err += d.toString()));
    p.on("close", (code) => (code === 0 ? resolve() : reject(new Error(err || `ffmpeg exit ${code}`))));
  });
  return out;
}

async function segmentWav(inputWav: string, segmentSec = 90): Promise<string[]> {
  const { bin } = resolveFfmpeg();
  if (!bin) throw new Error("ffmpeg not available (install system ffmpeg or keep `ffmpeg-static`).");

  const outDir = path.join(tmpdir(), `whisper-seg-${randomUUID()}`);
  await fsp.mkdir(outDir, { recursive: true });
  const outPattern = path.join(outDir, "part-%03d.wav");

  await new Promise<void>((resolve, reject) => {
    const args = [
      "-y",
      "-i", inputWav,
      "-f", "segment",
      "-segment_time", String(segmentSec),
      "-c", "copy",
      "-reset_timestamps", "1",
      outPattern
    ];
    const p = spawn(bin, args);
    let err = "";
    p.stderr.on("data", d => (err += d.toString()));
    p.on("close", code => (code === 0 ? resolve() : reject(new Error(err || `ffmpeg exit ${code}`))));
  });

  // Collect produced files in numeric order:
  const files = (await fsp.readdir(outDir))
    .filter(fn => fn.startsWith("part-") && fn.endsWith(".wav"))
    .map(fn => path.join(outDir, fn))
    .sort();
  return files;
}

// IMPORTANT: pass audio path POSITIONALLY (no --audio)
function runPyPositionalAudio(
  audioPath: string,
  extra: string[]
): Promise<{ code: number; stdout: string; stderr: string }> {
  const script = getTranscribeScript();
  return new Promise((resolve) => {
    const p = spawn(PYTHON_BIN, [script, ...extra, audioPath], {
      env: { ...process.env, PYTHONIOENCODING: "utf-8", PYTHONUNBUFFERED: "1" },
      windowsHide: true,
    });
    let stdout = "", stderr = "";
    p.stdout.on("data", (d) => (stdout += d.toString()));
    p.stderr.on("data", (d) => (stderr += d.toString()));
    p.on("close", (code) => resolve({ code: code ?? 1, stdout, stderr }));
    p.on("error", (e) => resolve({ code: 1, stdout: "", stderr: String(e?.message || e) }));
  });
}

async function getMultipartFile(req: FastifyRequest): Promise<any | null> {
  // Prefer single-file helper
  const f: any = await (req as any).file();
  if (f) return f;

  // Fallback: iterate parts (works for multiple form fields)
  const parts: any = (req as any).parts ? (req as any).parts() : null;
  if (!parts) return null;
  for await (const p of parts) {
    if (p?.type === "file" && (p?.fieldname === "file" || p?.fieldname === "audio")) return p;
  }
  return null;
}

async function transcribeHandler(req: FastifyRequest, reply: FastifyReply) {
  const file = await getMultipartFile(req);
  if (!file) return reply.code(400).send({ ok: false, error: "no file part; expected field 'file' or 'audio'" });

  const tmpIn = path.join(tmpdir(), `whisper-${randomUUID()}.upload`);
  await pump(file.file, createWriteStream(tmpIn));

  let tmpWav: string | null = null;
  let segs: string[] = [];
  try {
    // Convert once to mono wav (16kHz mono)
    tmpWav = await convertToMonoWav(tmpIn);

    // Split into ~90s segments to avoid long-run failures
    segs = await segmentWav(tmpWav, 90);

    // Transcribe each segment with your existing Python runner (offline)
    const outputs: string[] = [];
    const opts = ["--model", WHISPER_MODEL, "--device", WHISPER_DEVICE, "--compute", WHISPER_COMPUTE, "--clean"];

    for (const seg of segs) {
      const r = await runPyPositionalAudio(seg, opts);
      if (r.code !== 0) {
        return reply.code(500).send({
          ok: false,
          error: [
            `Transcription failed for segment: ${path.basename(seg)}`,
            "- Check 'python --version' works",
            "- Check 'python -m pip show faster-whisper'",
            "- Set WHISPER_DEVICE=auto if CUDA errors",
            "- Ensure ffmpeg or ffmpeg-static",
            "",
            "stderr:",
            r.stderr.trim() || "(empty)"
          ].join("\n"),
        });
      }
      outputs.push((r.stdout || "").trim());
    }

    // Stitch segments
    return reply.send({ ok: true, text: outputs.join("\n") });
  } catch (e: any) {
    return reply.code(500).send({ ok: false, error: String(e?.message || e) });
  } finally {
    // Cleanup best-effort
    fsp.unlink(tmpIn).catch(() => void 0);
    if (tmpWav) fsp.unlink(tmpWav).catch(() => void 0);
    if (segs && segs.length) {
      // remove segment files
      await Promise.all(segs.map(p => fsp.unlink(p).catch(() => void 0)));
      // try removing their parent directory if empty
      try {
        const dir = path.dirname(segs[0]);
        await fsp.rmdir(dir);
      } catch {}
    }
  }
}

export async function registerWhisperRoutes(app: FastifyInstance) {
  // diag endpoints (JSON responses) — unchanged
  app.get("/whisper/diag", async (_req, reply) => {
    const r = await runPyPositionalAudio("", ["--diag", "--model", WHISPER_MODEL, "--device", WHISPER_DEVICE, "--compute", WHISPER_COMPUTE]);
    try {
      const j = JSON.parse(r.stdout || "{}");
      return reply.send(j);
    } catch {
      return reply.send({ ok: false, error: r.stderr || r.stdout, python: PYTHON_BIN });
    }
  });
  app.get("/api/whisper/diag", async (_req, reply) => {
    const r = await runPyPositionalAudio("", ["--diag", "--model", WHISPER_MODEL, "--device", WHISPER_DEVICE, "--compute", WHISPER_COMPUTE]);
    try {
      const j = JSON.parse(r.stdout || "{}");
      return reply.send(j);
    } catch {
      return reply.send({ ok: false, error: r.stderr || r.stdout, python: PYTHON_BIN });
    }
  });

  app.post("/whisper/transcribe", transcribeHandler);
  app.post("/api/whisper/transcribe", transcribeHandler);
  app.post("/transcribe", transcribeHandler);
}
