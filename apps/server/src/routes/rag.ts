// apps/server/src/routes/rag.ts
import type { FastifyInstance, FastifyReply, FastifyRequest } from "fastify";
import fs from "node:fs";
import fsp from "node:fs/promises";
import path from "node:path";
import { randomUUID, createHash } from "node:crypto";
import { pipeline } from "node:stream/promises";
import pdfParse from "pdf-parse";

// ──────────────────────────────────────────────────────────────
// Config (OFFLINE via Ollama) & storage
// ──────────────────────────────────────────────────────────────
const OLLAMA_URL = process.env.OLLAMA_URL || "http://127.0.0.1:11434";
const EMBED_MODEL = process.env.EMBED_MODEL || "nomic-embed-text:latest";
const GEN_MODEL = process.env.DEFAULT_MODEL || "llama3.1:latest";
const GEN_NUM_CTX = Number(process.env.GEN_NUM_CTX || 32768);

// Python extractor service configuration
const EXTRACTOR_URL = process.env.EXTRACTOR_URL || "http://127.0.0.1:8001";
const EXTRACTOR_ENABLE = process.env.EXTRACTOR_ENABLE !== "0"; // ON by default
const RAG_ENABLE_OCR = process.env.RAG_ENABLE_OCR === "1";
const RAG_ENABLE_TABLES = process.env.RAG_ENABLE_TABLES === "1";

const DATA_DIR = path.resolve(process.cwd(), "data", "rag");
const FILE_DIR = path.join(DATA_DIR, "files");
const INDEX_FN = path.join(DATA_DIR, "index.json");

// ──────────────────────────────────────────────────────────────
// Types
// ──────────────────────────────────────────────────────────────
type FileMeta = {
  id: string;
  chatId?: string;
  name: string;
  path: string;
  size: number;
  pages?: number;
  uploadedAt: string;
};

type Vec = {
  id: string;
  fileId: string;
  chatId?: string;
  name: string;
  text: string;
  embedding: number[];
  headingPath?: string[];
  page?: number;  
};

type IndexData = { files: FileMeta[]; vectors: Vec[] };

// Python extractor types
type ExtractorBlock = {
  type: string;
  text?: string;
  cells?: string[][];
  page?: number;
  bbox?: number[];
  headingPath?: string[];
};

type ExtractorResponse = {
  blocks: ExtractorBlock[];
  meta: {
    pages?: number;
    [key: string]: any;
  };
};

let RAG_ROUTES_REGISTERED = false;

// ──────────────────────────────────────────────────────────────
// Python Extractor Integration
// ──────────────────────────────────────────────────────────────

/**
 * Check if the Python extractor service is available
 */
async function isExtractorAvailable(): Promise<boolean> {
  if (!EXTRACTOR_ENABLE) return false;
  
  try {
    const response = await fetch(`${EXTRACTOR_URL}/health`, {
      method: "GET",
      signal: AbortSignal.timeout(2000), // 2 second timeout
    });
    return response.ok;
  } catch {
    return false;
  }
}

/**
 * Extract content using the Python extractor service
 */
async function extractWithPython(
  buffer: Buffer,
  filename: string,
  enableOcr: boolean = RAG_ENABLE_OCR,
  enableTables: boolean = RAG_ENABLE_TABLES
): Promise<{ text: string; pages?: number }> {
  try {
    const formData = new FormData();
    const uint8Array = new Uint8Array(buffer);
    const blob = new Blob([uint8Array]);
    formData.append("file", blob, filename);
    formData.append("enable_ocr", enableOcr ? "1" : "0");
    formData.append("enable_tables", enableTables ? "1" : "0");

    // FIXED: Much more aggressive timeout scaling
    const fileSizeMB = buffer.length / (1024 * 1024);
    let timeoutMs: number;
    
    if (fileSizeMB < 1) {
      timeoutMs = 60000;   // 1 minute for small files
    } else if (fileSizeMB < 3) {
      timeoutMs = 180000;  // 3 minutes for medium files (your PDFs)
    } else if (fileSizeMB < 10) {
      timeoutMs = 300000;  // 5 minutes for large files
    } else {
      timeoutMs = 600000;  // 10 minutes for very large files
    }
    
    console.log(`Python extractor timeout: ${Math.round(timeoutMs/1000)}s for ${filename} (${fileSizeMB.toFixed(2)}MB)`);
    
    const response = await fetch(`${EXTRACTOR_URL}/extract`, {
      method: "POST",
      body: formData,
      signal: AbortSignal.timeout(timeoutMs),
    });

    if (!response.ok) {
      const errorText = await response.text().catch(() => 'Unknown error');
      throw new Error(`Extractor service returned ${response.status}: ${errorText}`);
    }

    const result: ExtractorResponse = await response.json();
    
    if (!result.blocks || result.blocks.length === 0) {
      console.warn(`Python extractor returned no blocks for ${filename}`);
      throw new Error("No content blocks returned from extractor");
    }
    
    // Enhanced text processing from blocks
    const textParts: string[] = [];
    let currentSection = "";
    
    for (const block of result.blocks) {
      switch (block.type) {
        case "heading":
          if (block.text) {
            if (currentSection.trim()) {
              textParts.push(currentSection.trim());
              currentSection = "";
            }
            const headingLevel = block.headingPath?.length || 1;
            const prefix = "#".repeat(Math.min(headingLevel, 6));
            textParts.push(`\n${prefix} ${block.text}\n`);
          }
          break;
          
        case "paragraph":
          if (block.text) {
            currentSection += block.text + "\n\n";
          }
          break;
          
        case "table":
          if (block.cells && block.cells.length > 0) {
            const tableText = convertTableToMarkdown(block.cells);
            currentSection += tableText + "\n\n";
          }
          break;
          
        default:
          if (block.text) {
            currentSection += block.text + "\n\n";
          }
      }
    }
    
    if (currentSection.trim()) {
      textParts.push(currentSection.trim());
    }
    
    const fullText = textParts.join("\n").trim();
    
    console.log(`Python extractor SUCCESS: ${filename} -> ${fullText.length} chars from ${result.blocks.length} blocks`);
    
    return {
      text: fullText,
      pages: result.meta.pages
    };
    
  } catch (error) {
    console.error(`Python extractor FAILED for ${filename}:`, error);
    throw error;
  }
}

/**
 * Convert table cells to markdown format
 */
function convertTableToMarkdown(cells: string[][]): string {
  if (!cells || cells.length === 0) return "";
  
  const maxCols = Math.max(...cells.map(row => row.length));
  const normalizedRows = cells.map(row => {
    const normalized = [...row];
    while (normalized.length < maxCols) {
      normalized.push("");
    }
    return normalized;
  });
  
  const header = normalizedRows[0];
  const separator = Array(maxCols).fill("---");
  
  const lines = [
    "| " + header.join(" | ") + " |",
    "| " + separator.join(" | ") + " |",
  ];
  
  for (let i = 1; i < normalizedRows.length; i++) {
    lines.push("| " + normalizedRows[i].join(" | ") + " |");
  }
  
  return lines.join("\n");
}

// ──────────────────────────────────────────────────────────────
// Fallback extraction methods (existing code)
// ──────────────────────────────────────────────────────────────

async function extractDocxBuffer(buf: Buffer) {
  try {
    const mammoth = await import("mammoth");
    const { value } = await (mammoth as any).extractRawText({ buffer: buf });
    return value || "";
  } catch { 
    return ""; 
  }
}

async function extractPdfBuffer(buf: Buffer) {
  try {
    const pdf = await pdfParse(buf);
    return (pdf?.text || "").trim();
  } catch { 
    return ""; 
  }
}

/**
 * Enhanced extraction with fallback support
 */
async function extractDocument(buffer: Buffer, filename: string): Promise<{ text: string; pages?: number }> {
  const lowerName = filename.toLowerCase();
  
  // First, try the Python extractor if available
  if (await isExtractorAvailable()) {
    try {
      console.log(`Using Python extractor for: ${filename}`);
      return await extractWithPython(buffer, filename);
    } catch (error) {
      console.warn(`Python extractor failed for ${filename}, falling back to Node.js extraction:`, error);
    }
  } else {
    console.log(`Python extractor not available, using Node.js fallback for: ${filename}`);
  }
  
  // Fallback to Node.js based extraction
  let text = "";
  let pages: number | undefined;
  
  if (lowerName.endsWith(".pdf")) {
    try {
      const parsed = await pdfParse(buffer);
      text = (parsed?.text || "").trim();
      pages = parsed?.numpages;
    } catch (error) {
      console.error("PDF extraction failed:", error);
      text = "";
    }
  } else if (lowerName.endsWith(".docx")) {
    try {
      text = await extractDocxBuffer(buffer);
    } catch (error) {
      console.error("DOCX extraction failed:", error);
      text = "";
    }
  } else if (lowerName.match(/\.(txt|md|csv|json|xml|html)$/)) {
    try {
      text = buffer.toString("utf-8");
    } catch (error) {
      console.error("Text file extraction failed:", error);
      text = "";
    }
  } else {
    // For unknown file types, try to extract as text
    try {
      text = buffer.toString("utf-8");
    } catch {
      text = `[Binary file: ${filename}]`;
    }
  }
  
  return { text: text || `[Could not extract text from: ${filename}]`, pages };
}

// ──────────────────────────────────────────────────────────────
// FS helpers
// ──────────────────────────────────────────────────────────────
async function ensure() {
  await fsp.mkdir(FILE_DIR, { recursive: true });
  await fsp.mkdir(DATA_DIR, { recursive: true });
  if (!fs.existsSync(INDEX_FN)) {
    const init: IndexData = { files: [], vectors: [] };
    await fsp.writeFile(INDEX_FN, JSON.stringify(init, null, 2), "utf-8");
  }
}

async function loadIndex(): Promise<IndexData> {
  await ensure();
  const raw = await fsp.readFile(INDEX_FN, "utf-8");
  try { 
    return JSON.parse(raw) as IndexData; 
  } catch { 
    return { files: [], vectors: [] }; 
  }
}

async function saveIndex(idx: IndexData) {
  await ensure();
  await fsp.writeFile(INDEX_FN, JSON.stringify(idx, null, 2), "utf-8");
}

// ──────────────────────────────────────────────────────────────
// Math & helpers
// ──────────────────────────────────────────────────────────────
function cosine(a: number[], b: number[]) {
  let dot = 0, na = 0, nb = 0;
  const n = Math.min(a.length, b.length);
  for (let i = 0; i < n; i++) {
    dot += a[i] * b[i];
    na += a[i] * a[i];
    nb += b[i] * b[i];
  }
  return dot / (Math.sqrt(na) * Math.sqrt(nb) + 1e-9);
}

// ──────────────────────────────────────────────────────────────
// Ollama (OFFLINE) clients
// ──────────────────────────────────────────────────────────────
async function embed(text: string): Promise<number[]> {
  const r = await fetch(`${OLLAMA_URL}/api/embeddings`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model: EMBED_MODEL, prompt: text }),
  });
  if (!r.ok) throw new Error(`embeddings failed: ${r.status} ${r.statusText}`);
  const j: any = await r.json();
  const v = j?.embedding ?? j?.embeddings?.[0] ?? j?.data?.[0]?.embedding;
  if (!Array.isArray(v)) throw new Error("No embedding vector returned from Ollama");
  return v as number[];
}

async function chat(messages: { role: "system" | "user" | "assistant"; content: string }[]) {
  const r = await fetch(`${OLLAMA_URL}/api/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      model: GEN_MODEL,
      messages,
      options: { temperature: 0.2, num_ctx: GEN_NUM_CTX, num_predict: -1 },
    }),
  });
  if (!r.ok) throw new Error(`chat failed: ${r.status} ${r.statusText}`);
  const j: any = await r.json();
  return (
    j?.message?.content ??
    j?.messages?.[j.messages?.length - 1]?.content ??
    j?.content ??
    ""
  ) as string;
}

async function generate(system: string, user: string): Promise<string> {
  return await chat([
    { role: "system", content: system },
    { role: "user", content: user },
  ]);
}


// ──────────────────────────────────────────────────────────────
// Splitting: headings + overlap (prevents "dies at 2.2")
// ──────────────────────────────────────────────────────────────
function splitIntoSections(full: string): { headingPath: string[], section: string }[] {
  const lines = (full || "").split("\n");
  const blocks: { headingPath: string[]; section: string }[] = [];
  let currentHeadingPath: string[] = [];
  let buf: string[] = [];

  const isHeading = (line: string) => {
    const trimmed = line.trim();
    // Improved heading patterns
    return (
      /^#+\s+.+/.test(trimmed) || // Markdown headers
      /^\d+\.?\s+[A-Z]/.test(trimmed) || // Numbered sections
      /^\d+\.\d+\.?\s+/.test(trimmed) || // Sub-sections
      /^[A-Z][A-Z\s]{2,}:?$/.test(trimmed) || // All caps headers
      /^(Abstract|Introduction|Conclusion|References|Methodology|Results|Discussion|Summary)/i.test(trimmed)
    );
  };

  const getHeadingLevel = (line: string): number => {
    const trimmed = line.trim();
    if (/^#{1}\s/.test(trimmed)) return 1;
    if (/^#{2}\s/.test(trimmed)) return 2;
    if (/^#{3}\s/.test(trimmed)) return 3;
    if (/^\d+\.?\s/.test(trimmed)) return 1;
    if (/^\d+\.\d+\.?\s/.test(trimmed)) return 2;
    if (/^\d+\.\d+\.\d+\.?\s/.test(trimmed)) return 3;
    return 1;
  };

  const push = () => {
    if (buf.length) {
      const content = buf.join("\n").trim();
      if (content.length > 20) { // Only add meaningful sections
        blocks.push({ 
          headingPath: currentHeadingPath.length ? [...currentHeadingPath] : ["Document Content"], 
          section: content 
        });
      }
    }
    buf = [];
  };

  for (const line of lines) {
    if (isHeading(line)) {
      push();
      const level = getHeadingLevel(line);
      const headingText = line.trim().replace(/^#+\s*/, "").replace(/^\d+(\.\d+)*\.?\s*/, "");
      
      // Update heading path based on level
      currentHeadingPath = currentHeadingPath.slice(0, level - 1);
      currentHeadingPath.push(headingText);
      
      buf.push(line);
    } else {
      buf.push(line);
    }
  }
  push();
  
  return blocks.length ? blocks : [{ headingPath: ["Full Document"], section: full }];
}


function chunkText(s: string, size = 2000, overlap = 400) {
  const sentences = s.match(/[^.!?]+[.!?]+/g) || [s];
  const chunks: string[] = [];
  let currentChunk = "";
  let overlapBuffer: string[] = [];
  
  for (const sentence of sentences) {
    // If adding this sentence would exceed size, start new chunk
    if (currentChunk.length + sentence.length > size && currentChunk.length > 0) {
      chunks.push(currentChunk.trim());
      
      // Create overlap from last few sentences
      const words = currentChunk.split(' ');
      const overlapWords = words.slice(-Math.floor(overlap / 5)); // Roughly overlap/5 words
      currentChunk = overlapWords.join(' ') + ' ' + sentence;
    } else {
      currentChunk += ' ' + sentence;
    }
  }
  
  if (currentChunk.trim()) {
    chunks.push(currentChunk.trim());
  }
  
  return chunks.filter(chunk => chunk.length > 50); // Filter very small chunks
}
// ──────────────────────────────────────────────────────────────
// Enhanced Indexing
// ──────────────────────────────────────────────────────────────
async function indexFile(fileId: string, name: string, fullPath: string, chatId?: string) {
  const idx = await loadIndex();
  const buf = await fsp.readFile(fullPath);

  console.log(`Indexing file: ${name} (${buf.length} bytes)`);
  
  const { text: rawText, pages } = await extractDocument(buf, name);
  
  if (!rawText || rawText.trim().length === 0) {
    console.warn(`No text extracted from file: ${name}`);
    return;
  }

  // Create document-level embedding for better retrieval
  const docSummary = rawText.slice(0, 3000); // First 3000 chars as document summary
  const docEmb = await embed(docSummary);
  
  const sections = splitIntoSections(rawText);
  const vecs: Vec[] = [];
  
  // Add document-level vector
  vecs.push({
    id: `${fileId}_doc_summary`,
    fileId,
    chatId,
    name,
    text: `[Document: ${name}]\n${docSummary}`,
    embedding: docEmb,
    headingPath: ["Document Summary"],
  });
  

  // Process sections with improved chunking
  for (const sec of sections) {
    const pieces = chunkText(sec.section, 2000, 400); // Larger chunks with more overlap
    
    for (let i = 0; i < pieces.length; i++) {
      const piece = pieces[i];
      if (piece.trim().length < 50) continue; // Skip very short chunks
      
      // Add context about position in document
      const contextualizedText = `[${sec.headingPath.join(" > ")}]\n${piece}`;
      
      const emb = await embed(contextualizedText);
      vecs.push({
        id: `${fileId}_${vecs.length}`,
        fileId,
        chatId,
        name,
        text: contextualizedText,
        embedding: emb,
        headingPath: sec.headingPath,
      });
    }
  }

  // Update file metadata
  const existingFileIdx = idx.files.findIndex(f => f.id === fileId);
  const fileMeta = {
    id: fileId,
    chatId,
    name,
    path: fullPath,
    size: buf.length,
    pages,
    uploadedAt: new Date().toISOString(),
  };
  
  if (existingFileIdx >= 0) {
    idx.files[existingFileIdx] = fileMeta;
  } else {
    idx.files.push(fileMeta);
  }

  // Remove old vectors for this file and add new ones
  idx.vectors = idx.vectors.filter(v => v.fileId !== fileId).concat(vecs);
  await saveIndex(idx);
  
  console.log(`Indexed ${vecs.length} chunks from ${name}`);
}
async function indexPdfBuffer(buf: Buffer, fileName: string, chatId?: string) {
  const fileId = createHash("sha1").update(fileName + Date.now().toString()).digest("hex");
  const idx = await loadIndex();

  console.log(`Indexing buffer: ${fileName} (${buf.length} bytes)`);
  
  // Use enhanced extraction
  const { text: rawText, pages } = await extractDocument(buf, fileName);
  
  if (!rawText || rawText.trim().length === 0) {
    console.warn(`No text extracted from buffer: ${fileName}`);
  }

  const sections = splitIntoSections(rawText || `[Document: ${fileName}]`);
  const vecs: Vec[] = [];

  for (const sec of sections) {
    const pieces = chunkText(sec.section, 1500, 200);
    for (const piece of pieces) {
      if (piece.trim().length < 10) continue; // Skip very short chunks
      
      const emb = await embed(piece);
      vecs.push({
        id: `${fileId}_${vecs.length}`,
        fileId,
        chatId,
        name: fileName,
        text: piece,
        embedding: emb,
        headingPath: sec.headingPath,
      });
    }
  }

  if (!idx.files.find((f) => f.id === fileId)) {
    idx.files.push({
      id: fileId,
      chatId,
      name: fileName,
      path: "",
      size: buf.length,
      pages,
      uploadedAt: new Date().toISOString(),
    });
  }

  idx.vectors = (idx.vectors || []).concat(vecs);
  await saveIndex(idx);
  
  console.log(`Indexed ${vecs.length} chunks from buffer ${fileName}`);
  
  return { 
    id: fileId, 
    name: fileName, 
    chunks: vecs.length, 
    pages, 
    size: buf.length, 
    chatId 
  };
}

function classifyQuery(q: string) {
  const s = (q || "").toLowerCase();
  return {
    isEnumeration:
      /(list|all|every|enumerate|how many|tables?|figures?|references?)/.test(s),
    isSpecificTable:
      /(table\s*\d+)/i.test(q),
    isReproduce:
      /(reproduce|exact|verbatim|full text|print the document|entire document)/.test(s),
  };
}

function suggestedRetrievalParams(q: string) {
  const c = classifyQuery(q);
  if (c.isReproduce) return { k: 120, perSectionCap: 12, budgetChars: 180_000 };
  if (c.isEnumeration || c.isSpecificTable) return { k: 80, perSectionCap: 8, budgetChars: 120_000 };
  return { k: 20, perSectionCap: 5, budgetChars: 48_000 };
}

function containsAny(hay: string, needles: string[]) {
  const s = hay.toLowerCase();
  return needles.some(n => s.includes(n.toLowerCase()));
}

function kwScore(q: string, text: string) {
  // Lightweight keyword score to boost relevant chunks for enumeration/captions
  let score = 0;
  if (/table\s*\d+/i.test(q) && /table\s*\d+/i.test(text)) score += 0.3;
  if (containsAny(q, ["table", "caption"]) && containsAny(text, ["table", "caption"])) score += 0.2;
  if (containsAny(q, ["reference", "references", "bibliography"]) && /\[\d+\]|\(\d{4}\)/.test(text)) score += 0.25;
  if (containsAny(q, ["figure", "fig."])) score += containsAny(text, ["figure", "fig."]) ? 0.2 : 0;
  return score;
}


// ──────────────────────────────────────────────────────────────
// Retrieval: MMR + per-section cap (unchanged)
// ──────────────────────────────────────────────────────────────
function mmrSelect(
  candidates: { v: Vec; s: number }[],
  k: number,
  lambda = 0.7,
  perSectionCap = 3
) {
  const selected: { v: Vec; s: number }[] = [];
  const usedBySection: Record<string, number> = {};
  const headingKey = (v: Vec) => (v.headingPath && v.headingPath.join(" / ")) || "ROOT";

  while (selected.length < Math.min(k, candidates.length)) {
    let bestIdx = -1;
    let bestVal = -Infinity;

    for (let i = 0; i < candidates.length; i++) {
      const c = candidates[i];
      const key = headingKey(c.v);
      const used = usedBySection[key] || 0;
      if (used >= perSectionCap) continue;

      const diversity = selected.length
        ? Math.max(...selected.map(s => cosine(c.v.embedding, s.v.embedding)))
        : 0;

      const val = lambda * c.s - (1 - lambda) * diversity;
      if (val > bestVal) { bestVal = val; bestIdx = i; }
    }

    if (bestIdx === -1) break;
    const picked = candidates.splice(bestIdx, 1)[0];
    selected.push(picked);
    const key = headingKey(picked.v);
    usedBySection[key] = (usedBySection[key] || 0) + 1;
  }

  return selected;
}

async function retrieve(
  question: string,
  topK = 20,
  perSectionCap = 5,
  chatId?: string,
  fileIds?: string[]
) {
  const idx = await loadIndex();

  // Pool by chat and optional file filter
  let pool = idx.vectors.filter(v => {
    if (chatId && v.chatId !== chatId) return false;
    if (fileIds && fileIds.length && !fileIds.includes(v.fileId)) return false;
    return true;
  });

  // Gate: avoid answering with empty context
  if (!pool.length) return [];

  const qemb = await embed(question);

  // Score all vectors
  const scored = pool.map(v => {
    let s = cosine(qemb, v.embedding);
    // Keyword-aware boost (helps for enumeration/captions)
    s += kwScore(question, v.text || "");
    // Prefer doc summaries lightly
    if ((v as any).isDocSummary) s += 0.15;
    return { v, s, isDocSummary: !!(v as any).isDocSummary };
  });

  // Keep the best N before MMR for speed (big docs)
  scored.sort((a, b) => b.s - a.s);
  const preN = Math.max(topK * 10, 200);
  const top = scored.slice(0, preN);

  // Split for a tiny preference to include summaries
  const docSummaries = top.filter(s => s.isDocSummary && s.s > 0.5).slice(0, 3);
  const regularChunks = top.filter(s => !s.isDocSummary);

  // Diversified selection
  const candidates = [...docSummaries, ...regularChunks];
  const selected = mmrSelect(candidates, topK, 0.65, perSectionCap);

  // Rerank for final ordering
  selected.sort((a, b) => b.s - a.s);

  // Hard cap the final packed set to a sane maximum (context builder will budget further)
  return selected.slice(0, topK).map(s => s.v);

}


// Back-compat export
export async function retrieveTopK(
  query: string,
  fileIds?: string[] | number,
  kOrChatId?: number | string,
  maybeChatId?: string
) {
  let fileFilter: string[] | undefined;
  let k = 20;
  let chatId: string | undefined;

  // Existing param parsing
  if (Array.isArray(fileIds)) {
    fileFilter = fileIds;
    if (typeof kOrChatId === "number") {
      k = kOrChatId;
      if (typeof maybeChatId === "string") chatId = maybeChatId;
    } else if (typeof kOrChatId === "string") {
      chatId = kOrChatId;
    }
  } else if (typeof fileIds === "number") {
    k = fileIds;
    if (typeof kOrChatId === "string") chatId = kOrChatId;
  } else {
    if (typeof kOrChatId === "number") {
      k = kOrChatId;
      if (typeof maybeChatId === "string") chatId = maybeChatId;
    } else if (typeof kOrChatId === "string") {
      chatId = kOrChatId;
    }
  }

  // Dynamic params
  const { k: sk, perSectionCap } = suggestedRetrievalParams(query);
  // If caller forced a tiny k, override upward for enumeration/reproduce so answers aren’t incomplete
  k = Math.max(k, sk);

  console.log(`RAG Query: chatId="${chatId}", k=${k}, fileFilter=${JSON.stringify(fileFilter)}`);

  const hits = await retrieve(query, k, perSectionCap, chatId, fileFilter);
  console.log(`RAG hits returned: ${hits.length} chunks`);

  return hits.map(h => ({ text: h.text }));
}


// ──────────────────────────────────────────────────────────────
// Route handlers (existing, unchanged except for error handling)
// ──────────────────────────────────────────────────────────────

async function listSimpleHandler(req: FastifyRequest, reply: FastifyReply) {
  try {
    const q: any = (req as any).query || {};
    const chatId = typeof q.chatId === "string" ? q.chatId.trim() : undefined;

    const idx = await loadIndex();
    const files = (chatId ? idx.files.filter(f => f.chatId === chatId) : idx.files)
      .map(f => ({ id: f.id, name: f.name }));

    return reply.send(files);
  } catch {
    return reply.code(500).send([]);
  }
}

async function listRichHandler(req: FastifyRequest, reply: FastifyReply) {
  try {
    const q: any = (req as any).query || {};
    const chatId = typeof q.chatId === "string" ? q.chatId.trim() : undefined;

    const idx = await loadIndex();
    const files = chatId ? idx.files.filter(f => f.chatId === chatId) : idx.files;

    return reply.send({ ok: true, files });
  } catch (e: any) {
    return reply.code(500).send({ ok: false, error: String(e?.message || e) });
  }
}

async function deleteFileHandler(req: FastifyRequest, reply: FastifyReply) {
  try {
    const body = (req.body as any) || {};
    const fileId = typeof body.fileId === "string" ? body.fileId.trim() : "";
    if (!fileId) return reply.code(400).send({ ok: false, error: "fileId required" });

    const idx = await loadIndex();
    const meta = idx.files.find(f => f.id === fileId);
    if (!meta) return reply.code(404).send({ ok: false, error: "not found" });

    idx.vectors = (idx.vectors || []).filter(v => v.fileId !== fileId);
    idx.files = (idx.files || []).filter(f => f.id !== fileId);

    if (meta.path) { 
      try { await fsp.unlink(meta.path); } catch {} 
    }

    await saveIndex(idx);
    return reply.send({ ok: true });
  } catch (e: any) {
    return reply.code(500).send({ ok: false, error: String(e?.message || e) });
  }
}

async function legacyUploadHandler(req: any, reply: FastifyReply) {
  const chatId = typeof req.query?.chatId === "string" ? req.query.chatId.trim() : undefined;
  const file = await req.file();
  if (!file) return reply.code(400).send({ ok: false, error: "No file uploaded" });

  const id = randomUUID();
  const safe = String(file.filename || "upload").replace(/[^\w.\-]+/g, "_");
  const dest = path.join(FILE_DIR, `${id}-${safe}`);

  try {
    await pipeline(file.file, fs.createWriteStream(dest));
    await indexFile(id, safe, dest, chatId);

    return reply.send({
      ok: true,
      file: {
        id,
        name: safe,
        size: (await fsp.stat(dest)).size,
        pages: undefined,
        chatId
      }
    });
  } catch (error: any) {
    console.error("Upload/index error:", error);
    return reply.code(500).send({ 
      ok: false, 
      error: "Failed to process file: " + String(error?.message || error) 
    });
  }
}

async function indexMultipartHandler(req: FastifyRequest, reply: FastifyReply) {
  const mp: any = await (req as any).file();
  if (!mp) return reply.code(400).send({ ok: false, error: "expected multipart 'file'" });
  const chatId = (mp.fields?.chatId?.value as string) || undefined;
  const fileName = mp.filename || `upload-${randomUUID()}.pdf`;

  const chunks: Buffer[] = [];
  for await (const part of mp.file) chunks.push(part as Buffer);
  const buf = Buffer.concat(chunks);

  try {
    const info = await indexPdfBuffer(buf, fileName, chatId);
    return reply.send({
      ok: true,
      file: {
        id: info.id,
        name: info.name,
        size: info.size ?? buf.length,
        pages: info.pages,
        chatId
      }
    });
  } catch (e: any) {
    console.error("Index buffer error:", e);
    return reply.code(500).send({ 
      ok: false, 
      error: "Failed to index file: " + String(e?.message || e) 
    });
  }
}

function packContext(chunks: Vec[], question: string, budgetChars = 60000) {
  // Group by file and heading path
  const fileGroups: Record<string, Record<string, string[]>> = {};
  
  for (const v of chunks) {
    const fileName = v.name || "Unknown";
    const headingKey = (v.headingPath && v.headingPath.join(" > ")) || "Content";
    
    if (!fileGroups[fileName]) {
      fileGroups[fileName] = {};
    }
    if (!fileGroups[fileName][headingKey]) {
      fileGroups[fileName][headingKey] = [];
    }
    
    // Remove redundant heading from text if present
    const cleanText = v.text.replace(/^\[.*?\]\n/, '').trim();
    fileGroups[fileName][headingKey].push(cleanText);
  }
  
  // Build structured context
  const contextParts: string[] = [];
  let used = question.length + 2000;
  
  for (const [fileName, sections] of Object.entries(fileGroups)) {
    let fileContext = `\n=== Document: ${fileName} ===\n`;
    
    for (const [heading, texts] of Object.entries(sections)) {
      const sectionContent = `\n### ${heading}\n${texts.join("\n\n")}`;
      
      if (used + sectionContent.length > budgetChars) {
        // Try to add at least part of it
        const partial = sectionContent.slice(0, budgetChars - used - 100);
        if (partial.length > 500) {
          fileContext += partial + "\n[... section truncated ...]";
        }
        break;
      }
      
      fileContext += sectionContent;
      used += sectionContent.length;
    }
    
    if (used < budgetChars) {
      contextParts.push(fileContext);
    } else {
      break;
    }
  }
  
  return contextParts.join("\n\n");
}

async function askHandler(req: FastifyRequest, reply: FastifyReply) {
  const body = (req.body as any) || {};
  const { question, topK = 10, perSectionCap = 3, chatId, fileIds } = body; // Back to original defaults
  if (!question) return reply.code(400).send({ ok: false, error: "missing 'question'" });

  try {
    const hits = await retrieve(question, topK, perSectionCap, chatId, fileIds);
    return reply.send({
      ok: true,
      count: hits.length,
      chunks: hits.map(h => ({
        id: h.id, fileId: h.fileId, headingPath: h.headingPath, text: h.text,
      })),
    });
  } catch (e: any) {
    return reply.code(500).send({ ok: false, error: String(e?.message || e) });
  }
}

async function qaHandler(req: FastifyRequest, reply: FastifyReply) {
  const body = (req.body as any) || {};
  const { question, chatId, fileIds } = body;
  if (!question) return reply.code(400).send({ ok: false, error: "missing 'question'" });

  const { k, perSectionCap, budgetChars } = suggestedRetrievalParams(question);

  try {
    // Guard: ensure we have vectors to work with
    const idx = await loadIndex();
    const have = idx.vectors.some(v => !chatId || v.chatId === chatId);
    if (!have) return reply.code(423).send({ ok: false, error: "Indexing in progress or no files in this chat." });

    const hits = await retrieve(question, k, perSectionCap, chatId, fileIds);
    if (!hits.length) return reply.send({ ok: true, answer: "No relevant context found.", sources: [] });

    const context = packContext(hits, question, budgetChars);

    const system = `You are a precise document assistant. Your task is to answer questions based ONLY on the provided context.

IMPORTANT RULES:
1. Use ONLY information from the provided CONTEXT below
2. If information is not in the context, say "This information is not available in the provided documents"
3. Cite specific sections using [Section Name] format
4. Be comprehensive - include ALL relevant information from the context
5. Maintain the structure and organization of the source material
6. If multiple documents discuss the topic, synthesize the information clearly`;

    const user = `CONTEXT (from uploaded documents):
${context}

QUESTION:
${question}`;

    const answer = await generate(system, user);
    return reply.send({
      ok: true,
      answer: answer.trim(),
      sources: hits.map(h => ({
        fileId: h.fileId, name: h.name, page: h.page, headingPath: h.headingPath
      })),
    });
  } catch (e: any) {
    return reply.code(500).send({ ok: false, error: String(e?.message || e) });
  }
}


async function clearHandler(_req: FastifyRequest, reply: FastifyReply) {
  try {
    await saveIndex({ files: [], vectors: [] });
    return reply.send({ ok: true });
  } catch (e: any) {
    return reply.code(500).send({ ok: false, error: String(e?.message || e) });
  }
}

// ──────────────────────────────────────────────────────────────
// Register routes (both /api/rag/* and /rag/*)
// ──────────────────────────────────────────────────────────────
export async function registerRagRoutes(app: FastifyInstance) {
  if (RAG_ROUTES_REGISTERED) {
    app.log?.warn?.("registerRagRoutes called more than once — skipping duplicate registration.");
    return;
  }
  RAG_ROUTES_REGISTERED = true;

  await ensure();

  // Log extractor availability on startup
  const extractorAvailable = await isExtractorAvailable();
  console.log(`Python extractor service: ${extractorAvailable ? 'AVAILABLE' : 'NOT AVAILABLE'} at ${EXTRACTOR_URL}`);
  console.log(`OCR enabled: ${RAG_ENABLE_OCR}, Tables enabled: ${RAG_ENABLE_TABLES}`);

  // ── LIST (lets the UI show chips above the composer) ──────────────
  app.get("/api/rag/list", listRichHandler);   // { ok, files: [...] }
  app.get("/rag/list", listRichHandler);       // keep parity
  app.get("/rag/files", listSimpleHandler);    // ✅ plain array [{id,name}] for legacy UI chips

  // ── DELETE (legacy POST: what the ❌ button currently calls) ───────
  app.post("/rag/delete", deleteFileHandler);

  // ── DELETE (new RESTful style; safe to keep alongside) ────────────
  app.delete("/api/rag/file/:id", async (req, reply) => {
    (req as any).body = { fileId: (req.params as any).id };
    return deleteFileHandler(req, reply);
  });
  app.delete("/rag/file/:id", async (req, reply) => {
    (req as any).body = { fileId: (req.params as any).id };
    return deleteFileHandler(req, reply);
  });

  // ── UPLOAD (legacy stream-to-disk → index) ────────────────────────
  app.post("/rag/upload", legacyUploadHandler);

  // ── INDEX (multipart pdf buffer) ─────────────────────────────────
  app.post("/api/rag/index", indexMultipartHandler);
  app.post("/rag/index", indexMultipartHandler);

  // ── ASK (retrieve only) ──────────────────────────────────────────
  app.post("/api/rag/ask", askHandler);
  app.post("/rag/ask", askHandler);
  app.post("/rag/query", askHandler);

  // ── QA (retrieve + compose) ──────────────────────────────────────
  app.post("/api/rag/qa", qaHandler);
  app.post("/rag/qa", qaHandler);

  // ── CLEAR (wipe all files for a chat) ────────────────────────────
  app.post("/api/rag/clear", clearHandler);
  app.post("/rag/clear", clearHandler);

    // ── SUMMARY (get document summaries) ─────────────────────────────
  app.post("/api/rag/summary", async (req: FastifyRequest, reply: FastifyReply) => {
    const body = (req.body as any) || {};
    const { chatId, fileIds } = body;
    
    const idx = await loadIndex();
    const summaries = idx.vectors.filter(v => 
      v.id.includes('doc_summary') &&
      (!chatId || v.chatId === chatId) &&
      (!fileIds || fileIds.includes(v.fileId))
    );
    
    return reply.send({
      ok: true,
      summaries: summaries.map(s => ({
        file: s.name,
        summary: s.text.replace(/^\[Document:.*?\]\n/, '')
      }))
    });
  });


  // ── HEALTH/DEBUG endpoints ───────────────────────────────────────
  app.get("/api/rag/health", async (req, reply) => {
    const extractorStatus = await isExtractorAvailable();
    return reply.send({
      ok: true,
      extractor: {
        available: extractorStatus,
        url: EXTRACTOR_URL,
        ocrEnabled: RAG_ENABLE_OCR,
        tablesEnabled: RAG_ENABLE_TABLES
      },
      ollama: {
        url: OLLAMA_URL,
        embedModel: EMBED_MODEL,
        genModel: GEN_MODEL
      }
    });
  });

  app.get("/rag/health", async (req, reply) => {
    const extractorStatus = await isExtractorAvailable();
    return reply.send({
      ok: true,
      extractor: {
        available: extractorStatus,
        url: EXTRACTOR_URL,
        ocrEnabled: RAG_ENABLE_OCR,
        tablesEnabled: RAG_ENABLE_TABLES
      },
      ollama: {
        url: OLLAMA_URL,
        embedModel: EMBED_MODEL,
        genModel: GEN_MODEL
      }
    });
  });
}
