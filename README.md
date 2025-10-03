# ARGON (Monorepo Scaffold)
Fresh React WebUI for an Ollama-first assistant.

## Workspaces
- apps/web     — React + Vite (TypeScript)
- apps/server  — Node server (Fastify) for tools, RAG, voice, automations
- packages/*   — shared libs (core types, ui, rag, tools, voice)
- extensions/* — optional add-ons

## Quick start
1) cd argon
2) npm install
3) npm run dev          # starts web app on http://localhost:5173
   npm run server       # starts server on http://localhost:8787

This is a scaffold. We'll fill important files next.
