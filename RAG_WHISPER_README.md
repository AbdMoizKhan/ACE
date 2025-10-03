# RAG + Whisper Add-on

This patch adds a minimal Retrieval-Augmented Generation (RAG) pipeline (via LangChain text splitting + Ollama embeddings) and a Whisper-powered transcription endpoint to the existing Argon server **without** changing the core model selection or response generation logic.

## Summary
- **RAG endpoints**
  - `POST /rag/upload` — upload `.txt`, `.md`, `.pdf` files (multipart). Extracts text, chunks with `RecursiveCharacterTextSplitter`, embeds with **Ollama** embeddings, and saves an index to `data/vector_index.json`.
  - `POST /rag/query` — semantic search over the index; returns top chunks with cosine similarity.
  - `POST /rag/answer` — non-streaming RAG answer (adds context and calls the same Ollama chat path).
  - `POST /rag/chat` — streaming RAG chat. Prepends a system message with retrieved context, then streams tokens just like `/chat`.
- **Whisper endpoint**
  - `POST /whisper/transcribe` — multipart audio upload. Uses OpenAI (if `OPENAI_API_KEY` is set) or falls back to a local **faster-whisper** Python script (`apps/server/scripts/transcribe.py`). 
- **Static tools page**
  - Visit `/tools/tools.html` to try uploads, queries, and transcription from a simple UI.

## Setup
1. Start **Ollama** locally (same as before). Optionally pull an embedding model, e.g.:
   ```bash
   ollama pull nomic-embed-text
   ```
2. Install JS deps and run the server (monorepo style as before):
   ```bash
   cd apps/server
   npm install
   npm run dev
   ```
3. (Optional, for offline transcription) Set up Python deps:
   ```bash
   pip3 install faster-whisper
   # also ensure ffmpeg is installed on your system
   ```
4. (Optional, for OpenAI transcription) set `OPENAI_API_KEY` and optionally `WHISPER_MODEL=gpt-4o-mini-transcribe`.

## Environment variables
- `OLLAMA_BASE_URL` (default `http://127.0.0.1:11434`)
- `OLLAMA_EMBEDDING_MODEL` (default `nomic-embed-text`)
- `OPENAI_API_KEY` (optional, enables cloud Whisper)
- `WHISPER_MODEL` (default `gpt-4o-mini-transcribe`)
- `PYTHON_BIN` (default `python3`)

## Notes
- Your existing `/chat`, `/models`, `/stop` are untouched. The RAG routes **add** context and then call the same generation path, preserving your proven behavior.
- The vector index is a compact JSON file (`data/vector_index.json`) for easy portability to another machine.
- The tools page is intentionally simple and does not change your existing web app.
