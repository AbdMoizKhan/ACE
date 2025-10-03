import React, { useEffect, useMemo, useRef, useState, useCallback } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  fetchModels,
  selectModel,
  streamChat,
  transcribeMediaChunked,
  uploadRagFile,
  ragQuery,
  deleteRagFile,
} from "./lib/api";
import type { ChatMessage } from "./lib/api";
import "../styles.css";

/* ───────────────────────── Types / Utils ───────────────────────── */
type Role = "user" | "assistant";
type Msg = { id: string; role: Role; content: string; think?: string; streaming?: boolean };
type Chat = {
  id: string;
  title: string;
  messages: Msg[];
  createdAt: number;
  updatedAt: number;
  files?: Array<{ id: string; name: string }>;
};
type Theme = "light" | "dark" | "system";

const LS_CHATS = "argon_chats";
const LS_PROFILE = "argon_profile";
const LS_THEME = "argon_theme";

const cx = (...xs: Array<string | false | undefined>) => xs.filter(Boolean).join(" ");
const now = () => Date.now();
const isMediaExt = (name: string) => /\.(mp3|wav|m4a|aac|flac|ogg|oga|webm|mp4|m4v|mov)$/i.test(name);

/* expose to window */
declare global { interface Window { refreshFiles?: (chatId?: string) => Promise<void> | void; } }

/* ───────────────────── Theme + layout overrides ───────────── */
function ThemeOverrides() {
  return (
    <style>{`
      /* remove overlays */
      .main::before,.main::after, .chatwrap::before,.chatwrap::after, .chatcol::before,.chatcol::after,
      .composer::before,.composer::after { content:none!important; backdrop-filter:none!important; background:transparent!important; border:0!important; }

      html, body { overflow-x:hidden; } /* prevent single-frame overflow during transitions */

      /* =====================  TOKENS  ===================== */
    :root[data-theme="dark"] {
      /* Background a touch lighter; sidebar noticeably darker for contrast */
      --bg:#222222;
      --text:#e6ebf2;
      --muted:#9aa3b2;
      --panel-bg:transparent;
      --panel-border:rgba(255,255,255,.06);

      /* darker than bg */
      --surface:#1a1a1a;          /* sidebar/composer/model picker */
      --surface-text:#e8edf6;

      --bubble-user:#121823;
      --bubble-assistant:#222222;

      /* Code bubbles (BODY) */
      --code-bg:#1A1A1A;
      --code-text:#e6ebf2;

      /* Code bubble header + inline chips */
      --codebar-bg:#1A1A1A;
      --codebar-text:#CFD7E4;
      --code-inline-bg:rgba(26, 26, 26, 1);

      --table-border: rgba(255,255,255,.12);
      --table-row-alt: rgba(255,255,255,.04);

      --btn:#273142; --btn-text:#e6ebf2;
    }

    :root[data-theme="light"] {
      --bg:#ffffff;                /* page background */
      --text:#0b0f17;              /* primary text (chat text) */
      --muted:#6b7280;
      --panel-bg:transparent;
      --panel-border:rgba(0,0,0,.08);

      /* Very light gray for sidebar, composer, model selector */
      --surface:#E1E1E1;
      --surface-text:#10141c;

      --bubble-user:#ffffff;
      --bubble-assistant:#ffffff;

      /* ✅ Lighter code appearance for light theme */
      --code-bg:#f6f9fc;           /* body of code block (lighter than before) */
      --code-text:#0b0f17;         /* dark readable text */

      /* header + inline */
      --codebar-bg:#f1f5fb;        /* gentle header strip */
      --codebar-text:#384454;      /* calm, readable label/icons */
      --code-inline-bg:rgba(0,0,0,.06);

      --table-border: rgba(0,0,0,.12);
      --table-row-alt: rgba(0,0,0,.035);

      --btn:#273142; --btn-text:#e6ebf2;
    }

      body, .app, .main, .chatwrap, .chatcol, .composer { background: var(--bg) !important; }
      body { color: var(--text); font-smoothing: antialiased; -webkit-font-smoothing: antialiased; }

      /* Scrollbars */
      body, .chatwrap, .sidebar { scrollbar-width: thin; scrollbar-color: rgba(127,127,127,.35) transparent; }
      body::-webkit-scrollbar, .chatwrap::-webkit-scrollbar, .sidebar::-webkit-scrollbar { width:10px; }
      body::-webkit-scrollbar-thumb, .chatwrap::-webkit-scrollbar-thumb, .sidebar::-webkit-scrollbar-thumb { background: rgba(127,127,127,.35); border-radius:8px; }

      /* Sidebar surface */
      .sidebar { background: var(--surface); color: var(--surface-text); }
      .sidebar .srow--active { background: rgba(255,255,255,.06); }
      .sidebar .srow__title, .sidebar .userpill__name { color: var(--surface-text); }

      /* +5px breathing room around the brand */
      .sidebar__head { height:auto; display:flex; align-items:center; padding:13px 10px; }
      .brand--header { font-weight:800; letter-spacing:2px; opacity:.95; font-size:26px; line-height:28px; height:28px; }

      /* New chat button surfaces */
      .sidebar__new { padding: 6px 10px 10px; }
      .sidebar__new button { width:100%; padding:12px 12px; border-radius:14px; background:rgba(0,0,0,.08); border:1px solid var(--panel-border); color: var(--surface-text); }
      :root[data-theme="light"] .sidebar__new button { background: rgba(0,0,0,.04); }

      /* Collapsed chat "dot" bubbles (no blue outline/ring; compact spacing) */
      .srow { padding: 4px 8px; min-height: 34px; display:flex; align-items:center; gap:8px; border-radius: 10px; }
      .srow__title { font-size: 14px; line-height: 18px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
      .srow__menu { margin-left:auto; background:transparent; border:none; color: var(--surface-text); cursor:pointer; opacity:.8; }
      .srow__popup { position:absolute; right:10px; top:32px; background:var(--bg); border:1px solid var(--panel-border); border-radius:12px; padding:6px; z-index:3; }
      .srow__popup button { display:block; width:100%; text-align:left; padding:6px 10px; background:transparent; border:none; color:var(--text); cursor:pointer; border-radius:8px; }
      .srow__popup button:hover { background: rgba(127,127,127,.12); }

      .srow__dot {
        width: 30px;
        height: 30px;
        border-radius: 50%;
        margin: 4px auto;
        display: flex;
        align-items: center;
        justify-content: center;
        background: rgba(255,255,255,.16);
        border: 1px solid var(--panel-border);
        position: relative;
        cursor: pointer;
        outline: none;            /* remove default blue outline */
      }
      .srow__dot::-moz-focus-inner { border:0; }
      .srow__dot:focus { outline:none; }
      .srow__dot::after {
        content: "";
        width: 7px;
        height: 7px;
        border-radius: 50%;
        background: rgba(255,255,255,.9);
        display: block;
      }
      .srow--active .srow__dot {
        /* no blue ring/outline; just a subtle solid state */
        background: rgba(53,109,243,.92);
        border-color: rgba(53,109,243,.92);
      }
      .srow--active .srow__dot::after { background: #ffffff; }

      /* Bubbles & markdown text
         ↓ font-size reduced by ~1 step for both prompts (user) and responses (assistant)
      */
      .bubble { background: var(--bubble-assistant); border: 1px solid var(--panel-border); color: var(--text); border-radius:16px; padding:18px 20px; box-shadow: 0 6px 20px rgba(0,0,0,.10); font-size:15px; line-height:1.55; }
      .bubble--user { background: var(--bubble-user); }
      .bubble p, .bubble li, .bubble ul, .bubble ol { color: var(--text); }

      /* Composer and model picker surfaces (tie to --surface for both themes) */
      .composer__box { background: var(--surface); border:1px solid var(--panel-border); }
      .composer__input { color: var(--surface-text); }
      .modelpicker__select { background: var(--surface); color: var(--surface-text); border: 1px solid var(--panel-border); }
      .modelpicker__label { color: var(--muted); }

      /* Attach row chips */
      .attach-card { background: rgba(255,255,255,.06); border:1px solid var(--panel-border); }

      /* Code blocks (body) */
      .codebox{
        border:1px solid var(--panel-border);
        border-radius:12px;
        overflow:hidden;
        background:var(--code-bg);
        color:var(--code-text);
      }

      /* Top bar (language label + icons) */
      .codebox__bar{
        display:flex;
        align-items:center;
        justify-content:space-between;
        padding:8px 10px;
        border-bottom:1px solid var(--panel-border);
        background: var(--codebar-bg);
        color: var(--codebar-text);
      }
      .codebox__bar button{ background:transparent; border:none; color:inherit; cursor:pointer; font-size:14px; }

      /* Inline code chip */
      .inline-code{
        background: var(--code-inline-bg, rgba(127,127,127,.12));
        padding:2px 6px;
        border-radius:6px;
      }

      /* ✅ Markdown tables — proper rendering + responsive */
      .md-table-wrap { width:100%; overflow:auto; margin: 10px 0; }
      table.md-table { border-collapse: collapse; width: 100%; min-width: 420px; }
      .md-table th, .md-table td { border: 1px solid var(--table-border); padding: 8px 10px; text-align: left; vertical-align: top; }
      .md-table thead th { background: var(--codebar-bg); color: var(--codebar-text); position: sticky; top: 0; }
      .md-table tbody tr:nth-child(odd) { background: var(--table-row-alt); }
      .md-table caption { caption-side: bottom; padding: 6px 0; color: var(--muted); font-size: 13px; }

      /* Settings modal */
      .modal { position: fixed; inset: 0; display:flex; align-items:center; justify-content:center; background: rgba(0,0,0,.35); z-index: 40; }
      .modal__panel { background: var(--bg); border: 1px solid var(--panel-border); border-radius: 24px; padding: 18px; max-width: 960px; width: 92vw; max-height: 88vh; overflow: hidden; display: grid; grid-template-columns: 240px 1fr; gap: 20px; align-items: center; }
      .modal__body { display:block; margin:auto; }
      .frow { display:flex; align-items:center; gap:10px; margin:8px 0; }
      .frow > span { width:100px; color: var(--muted); }

      /* Composer controls */
      .composer { display:flex; flex-direction:column; gap:8px; }
      .composer__input { background:transparent; border:none; outline:none; resize:none; min-height:44px; max-height:180px; }
      .send { background: var(--btn); color: var(--btn-text); padding:10px 14px; border:none; border-radius:12px; cursor:pointer; }
      .send--stop { background:#703b3b; }
      .attach { cursor:pointer; }
      .micbtn { background:transparent; border:1px solid var(--panel-border); border-radius:12px; padding:8px 10px; cursor:pointer; color: var(--surface-text); }
      .micbtn.recording { border-color:#89b4ff; box-shadow:0 0 0 2px rgba(137,180,255,.15) inset; }

      .toast { position:absolute; left:50%; transform:translateX(-50%); bottom:calc(100% + 10px); background:rgba(0,0,0,.6); color:#fff; padding:8px 12px; border-radius:12px; }

      /* Markdown links */
      .md-a { color:#356df3; text-decoration:none; }
      .md-a:hover { text-decoration:underline; }

      /* Copy control BELOW bubble, no outline */
      .copy-under { margin-top:6px; display:flex; align-items:center; gap:6px; }
      .copy-under button { background:transparent; border:none; outline:none; cursor:pointer; opacity:.7; font-size:14px; }
      .copy-under button:hover { opacity:1; }

      /* Jump to bottom hover button */
      .jump-bottom {
        position: fixed; right: 22px; bottom: 110px;
        width: 42px; height: 42px; border-radius: 999px;
        background: rgba(0,0,0,.35); color: #fff; display:flex; align-items:center; justify-content:center;
        border: 1px solid var(--panel-border); cursor: pointer; z-index: 30;
        backdrop-filter: blur(4px);
      }
      :root[data-theme="light"] .jump-bottom { background: rgba(34,39,51,.85); } /* darker for white bg */
    `}</style>
  );
}

/* ───────────────────────── Markdown / Code ──────────────────── */
function CodeBlock({ code, lang }: { code: string; lang: string }) {
  const [copied, setCopied] = useState(false);
  const onCopy = async () => { try { await navigator.clipboard.writeText(code); setCopied(true); setTimeout(()=>setCopied(false), 900); } catch {} };
  const onDownload = () => {
    const blob = new Blob([code], { type: "text/plain;charset=utf-8" });
    const a = document.createElement("a"); a.href = URL.createObjectURL(blob);
    a.download = `snippet.${lang || "txt"}`; a.click(); URL.revokeObjectURL(a.href);
  };
  return (
    <div className="codebox">
      <div className="codebox__bar">
        <span className="codebox__lang">{lang || "text"}</span>
        <div className="codebox__actions"><button onClick={onCopy} title="Copy">⧉</button><button onClick={onDownload} title="Download">⭳</button></div>
      </div>
      <pre><code>{code}</code></pre>
      {copied && <div className="copy-toast">Copied</div>}
    </div>
  );
}
function MarkdownView({ text }: { text: string }) {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      components={{
        code({ inline, className, children }) {
          const src = String(children || "");
          const lang = /language-(\w+)/.exec(className || "")?.[1] || "text";
          return inline ? <code className="inline-code">{src}</code> : <CodeBlock code={src} lang={lang} />;
        },
        p({ children }) { return <p className="md-p">{children}</p>; },
        ul({ children }) { return <ul className="md-ul">{children}</ul>; },
        ol({ children }) { return <ol className="md-ol">{children}</ol>; },
        a({ href, children }) { return <a className="md-a" href={href} target="_blank" rel="noreferrer">{children}</a>; },

        /* ✅ Proper table rendering */
        table({ children }) { return <div className="md-table-wrap"><table className="md-table">{children}</table></div>; },
        thead({ children }) { return <thead>{children}</thead>; },
        tbody({ children }) { return <tbody>{children}</tbody>; },
        tr({ children }) { return <tr>{children}</tr>; },
        th({ children }) { return <th>{children}</th>; },
        td({ children }) { return <td>{children}</td>; },
      }}
    >
      {text}
    </ReactMarkdown>
  );
}

/* ───────────────────────── Chat bubble ───────────────────────── */
function MessageBubble({ role, content, think }: { role: Role; content: string; think?: string }) {
  const isUser = role === "user";
  const [copied, setCopied] = useState(false);
  const onCopy = async () => { try { await navigator.clipboard.writeText(content); setCopied(true); setTimeout(()=>setCopied(false), 900); } catch {} };

  return (
    <div className={cx("row", isUser ? "row--right" : "row--left")} style={{ marginBottom: 10 }}>
      <div className={cx("bubble", isUser ? "bubble--user" : "bubble--assistant")}>
        {!isUser && think?.trim() && (
          <details className="think"><summary>thinking…</summary><div className="think__body">{think.trim()}</div></details>
        )}
        <MarkdownView text={content} />
      </div>

      {/* copy control BELOW bubble */}
      <div className="copy-under" style={{ justifyContent: isUser ? "flex-end" : "flex-start" }}>
        <button onClick={onCopy} title="Copy">⧉</button>
        {copied && <span style={{ fontSize:12, opacity:.75 }}>Copied</span>}
      </div>
    </div>
  );
}

/* ───────────────────────── Model picker ───────────────────────── */
function ModelPicker({
  model, models, busy, onSelect, collapsed,
}: { model: string; models: string[]; busy: boolean; onSelect: (v: string) => void; collapsed: boolean }) {
  return (
    <div
      className="modelpicker"
      style={{
        margin: "10px 0 12px 15px",
        alignSelf: "flex-start",
        transition: "transform .25s ease",
        zIndex: 2,
      }}
    >
      <label className="modelpicker__label" style={{ marginRight: 8 }}>Model:</label>
      <select className="modelpicker__select" value={model} onChange={(e) => onSelect(e.target.value)} disabled={busy}>
        <option value="" disabled>Pick…</option>
        {models.map((m) => <option key={m} value={m}>{m}</option>)}
      </select>
      {busy && <span className="model-busy" style={{ marginLeft: 8, opacity: .8 }}>loading…</span>}
    </div>
  );
}

/* ───────────── Composer & Attachment chip ───────────── */
function AttachmentCard({ file, onRemove }: { file: { id: string; name: string }; onRemove: (id: string) => void; }) {
  return (
    <div className="attach-card" title={file.name}>
      <div className="attach-icon">📄</div>
      <div className="attach-meta"><strong className="attach-name">{file.name}</strong><span className="attach-sub">Document</span></div>
      <button className="attach-x" onClick={() => onRemove(file.id)} title="Remove">×</button>
    </div>
  );
}
function Composer(props: {
  value: string; onChange: (s: string) => void; onSend: () => void; onStop: () => void;
  onPickFile: (f: File) => void; toggleRec: () => void; micState: "" | "recording" | "transcribing";
  isStreaming: boolean; fileChips: Array<{ id: string; name: string }>; onRemoveFile: (id: string) => void;
}) {
  const taRef = useRef<HTMLTextAreaElement | null>(null);
  const autoGrow = () => {
    const ta = taRef.current; if (!ta) return;
    ta.style.height = "auto";
    const lh = parseFloat(getComputedStyle(ta).lineHeight || "20");
    const max = lh * 8 + 22;
    ta.style.height = Math.min(ta.scrollHeight, max) + "px";
    ta.style.overflowY = ta.scrollHeight > max ? "auto" : "hidden";
  };
  useEffect(() => { autoGrow(); }, [props.value]);

  return (
    <div className="composer" style={{ display:"flex", flexWrap:"wrap" }}>
      {props.fileChips.length > 0 && (
        <div className="attach-row" style={{ flexBasis:"100%", width:"100%", display:"flex", justifyContent:"center", flexWrap:"wrap", gap:8, margin:"0 0 10px 0" }}>
          {props.fileChips.map((f) => <AttachmentCard key={f.id} file={f} onRemove={props.onRemoveFile} />)}
        </div>
      )}

      <div className="composer__box" style={{ borderRadius:20, padding:12 }}>
        <textarea
          ref={taRef} className="composer__input" placeholder="Type your message…"
          value={props.value} onChange={(e) => props.onChange(e.target.value)} onInput={autoGrow}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); props.onSend(); } }}
          disabled={props.isStreaming}
        />
        <div className="composer__actions" style={{ display:"flex", alignItems:"center", gap:10 }}>
          <button className={cx("micbtn", props.micState === "recording" && "recording")} onClick={props.toggleRec} title="Record">🎤</button>
          <label className={cx("attach", props.isStreaming && "is-disabled")} title="Attach (RAG / Media)">
            <input hidden type="file" onChange={(e) => e.target.files && props.onPickFile(e.target.files[0])} disabled={props.isStreaming}/>
            📎
          </label>
          {!props.isStreaming ? <button className="send" onClick={props.onSend}>Send</button> : <button className="send send--stop" onClick={props.onStop}>Stop</button>}
        </div>
      </div>
    </div>
  );
}

/* ───────────────────────── Sidebar row ───────────────────────── */
function ChatRow({
  chat, active, onSelect, onRename, onDownload, onDelete, collapsed,
}: {
  chat: { id: string; title: string };
  active: boolean; collapsed: boolean;
  onSelect: (id: string) => void; onRename: (id: string) => void; onDownload: (id: string) => void; onDelete: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const onClick = (e: MouseEvent) => { if (!ref.current?.contains(e.target as any)) setOpen(false); };
    window.addEventListener("click", onClick);
    return () => window.removeEventListener("click", onClick);
  }, []);
  return (
    <div className={cx("srow", active && "srow--active")} onClick={() => onSelect(chat.id)} title={chat.title} style={{ position:"relative" }}>
      {collapsed ? (
        <div className="srow__dot" data-tip={chat.title} />
      ) : (
        <>
          <div className="srow__title">{chat.title || "Untitled"}</div>
          <button className="srow__menu" onClick={(e) => { e.stopPropagation(); setOpen((x) => !x); }}>…</button>
          {open && (
            <div className="srow__popup" ref={ref} onClick={(e) => e.stopPropagation()}>
              <button onClick={() => { setOpen(false); onRename(chat.id); }}>Rename</button>
              <button onClick={() => { setOpen(false); onDownload(chat.id); }}>Download</button>
              <button onClick={() => { setOpen(false); onDelete(chat.id); }}>Delete</button>
            </div>
          )}
        </>
      )}
    </div>
  );
}

/* ───────────────────────── Settings Modal ───────────────────── */
type SettingsTab = "general" | "profile" | "data" | "about";
function SettingsModal({
  theme, setTheme, profile, setProfile, onExport, onDeleteAll, onClose,
}: {
  theme: Theme; setTheme: (t: Theme) => void;
  profile: { name: string; email: string }; setProfile: (p: {name: string; email: string}) => void;
  onExport: () => void; onDeleteAll: () => void; onClose: () => void;
}) {
  const [tab, setTab] = useState<SettingsTab>("general");
  return (
    <div className="modal" role="dialog" aria-modal="true">
      <div className="modal__panel">
        <aside style={{ borderRight: "1px solid var(--panel-border)", paddingRight: 12, overflow:"auto" }}>
          {(["general","profile","data","about"] as SettingsTab[]).map((t) => (
            <button
              key={t}
              onClick={() => setTab(t)}
              style={{ display:"block", width:"100%", textAlign:"left", padding:"10px 12px", borderRadius:10, marginBottom:6, background: tab===t ? "rgba(127,127,127,.16)" : "transparent", border:"1px solid var(--panel-border)", color:"var(--text)" }}
            >{t[0].toUpperCase()+t.slice(1)}</button>
          ))}
        </aside>
        <section className="modal__body" style={{ paddingTop: 0 }}>
          {tab === "general" && (
            <>
              <h2>General</h2>
              <div style={{ display: "flex", gap: 12 }}>
                {(["light","dark","system"] as Theme[]).map((opt) => (
                  <button
                    key={opt}
                    onClick={() => setTheme(opt)}
                    style={{ padding: "14px 18px", borderRadius: 14, border: "1px solid var(--panel-border)", background: theme===opt ? "rgba(127,127,127,.16)" : "transparent", color:"var(--text)" }}
                  >{opt[0].toUpperCase()+opt.slice(1)}</button>
                ))}
              </div>
            </>
          )}
          {tab === "profile" && (
            <>
              <h2>Profile</h2>
              <label className="frow"><span>Name</span><input value={profile.name} onChange={(e)=>setProfile({...profile, name:e.target.value})} /></label>
              <label className="frow"><span>Email</span><input value={profile.email} onChange={(e)=>setProfile({...profile, email:e.target.value})} /></label>
            </>
          )}
          {tab === "data" && (
            <>
              <h2>Data</h2>
              <div className="frow"><span>Export all chats</span><button className="btn" onClick={onExport}>Export</button></div>
              <div className="frow"><span>Delete all chats</span><button className="btn btn--danger" onClick={onDeleteAll}>Delete all</button></div>
            </>
          )}
          {tab === "about" && (<><h2>About</h2><p>ACE-Codex UI • build {new Date().toISOString().slice(0,10)}</p></>)}
        </section>
        <button className="modal__close" onClick={onClose} aria-label="Close" style={{ position:"absolute", top:16, right:16 }}>✕</button>
      </div>
    </div>
  );
}

/* ───────────────────────── Mic banner ───────────────────────── */
function MicBanner({ state, bottom }: { state: "" | "recording" | "transcribing"; bottom: number }) {
  if (!state) return null;
  return (
    <div style={{
      position:"fixed", left:"50%", transform:"translateX(-50%)", padding:"6px 12px", borderRadius:999,
      background:"rgba(0,0,0,.4)", color:"#fff", border:"1px solid var(--panel-border)", display:"flex", alignItems:"center", gap:8, zIndex:6, pointerEvents:"none", bottom
    }}>
      {state === "recording" ? (<><span style={{display:"inline-flex",gap:2,alignItems:"flex-end",height:10}}><i style={{width:3,height:4,display:"block",background:"#89b4ff",borderRadius:2}}/><i style={{width:3,height:8,display:"block",background:"#89b4ff",borderRadius:2}}/><i style={{width:3,height:5,display:"block",background:"#89b4ff",borderRadius:2}}/></span> Recording…</>) : (<><span style={{width:8,height:8,borderRadius:"50%",background:"#89b4ff"}} /> Transcribing…</>)}
    </div>
  );
}

/* ───────────────────────────── App ──────────────────────────── */
export default function App() {
  /* title + favicon */
  useEffect(() => {
    document.title = "ACE-Codex";
    const svg = encodeURIComponent(`<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'><rect width='64' height='64' rx='12' fill='#1e2531'/><text x='50%' y='50%' dominant-baseline='middle' text-anchor='middle' font-family='Inter,Segoe UI,Arial' font-size='36' fill='#e9eefb'>A</text></svg>`);
    const href = `data:image/svg+xml;charset=UTF-8,${svg}`;
    let link: HTMLLinkElement | null = document.querySelector("link[rel='icon']");
    if (!link) { link = document.createElement("link"); link.rel = "icon"; document.head.appendChild(link); }
    link.href = href;
  }, []);

  /* theme */
  const [theme, setTheme] = useState<Theme>(() => (localStorage.getItem(LS_THEME) as Theme) || "dark");
  useEffect(() => {
    if (theme === "system") {
      document.documentElement.dataset.theme = window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    } else {
      document.documentElement.dataset.theme = theme;
    }
    localStorage.setItem(LS_THEME, theme);
  }, [theme]);

  /* UI state */
  const [collapsed, setCollapsed] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);

  /* profile */
  const [profile, setProfile] = useState<{name: string; email: string}>(() => {
    try { return JSON.parse(localStorage.getItem(LS_PROFILE) || "") || { name: "User", email: "user@example.com" }; }
    catch { return { name: "User", email: "user@example.com" }; }
  });
  useEffect(() => { localStorage.setItem(LS_PROFILE, JSON.stringify(profile)); }, [profile]);

  /* chats */
  const [chats, setChats] = useState<Chat[]>(() => {
    try { return JSON.parse(localStorage.getItem(LS_CHATS) || "[]"); } catch { return []; }
  });
  const [activeId, setActiveId] = useState<string>(() => (chats[0]?.id || ""));
  const active = useMemo(() => chats.find((c) => c.id === activeId) || null, [chats, activeId]);

  /* model */
  const [models, setModels] = useState<string[]>([]);
  const [model, setModel] = useState<string>("");
  const [modelBusy, setModelBusy] = useState(false);

  /* compose / stream */
  const [input, setInput] = useState("");
  const [toast, setToast] = useState<string | null>(null);

  /* scroll helper */
  const chatWrapRef = useRef<HTMLDivElement>(null);
  const sentinelRef = useRef<HTMLDivElement>(null);
  const [showScrollDown, setShowScrollDown] = useState(false);
  useEffect(() => {
    const rootEl = chatWrapRef.current; const el = sentinelRef.current;
    if (!rootEl || !el) return;
    const io = new IntersectionObserver((entries) => setShowScrollDown(!entries[0]?.isIntersecting), { root: rootEl, threshold: 1.0 });
    io.observe(el); return () => io.disconnect();
  }, []);
  useEffect(() => { chatWrapRef.current?.scrollTo({ top: 1e9 }); }, [active?.messages.length]);

  /* mic */
  const [micState, setMicState] = useState<"" | "recording" | "transcribing">("");
  const recRef = useRef<MediaRecorder | null>(null);
  const recChunks = useRef<Blob[]>([]);

  /* init */
  useEffect(() => {
    // Always ensure at least one chat exists and is selected
    if (!chats.length) {
      const c: Chat = {
        id: crypto.randomUUID(),
        title: "New chat",
        messages: [],
        files: [],
        createdAt: now(),
        updatedAt: now(),
      };
      setChats([c]);
      setActiveId(c.id);
    } else if (!activeId) {
      // If chats exist but no active selection, default to first
      setActiveId(chats[0].id);
    }
    fetchModels()
      .then((m: any) => {
        const list = Array.isArray(m) ? m : (m?.models || []);
        setModels(list || []);
        const first = (Array.isArray(m) ? "" : m?.current) || list?.[0] || "";
        if (first) { setModel(first); selectModel(first).catch(() => {}); }
      })
      .catch(() => setModels([]));
  }, []);
  useEffect(() => { localStorage.setItem(LS_CHATS, JSON.stringify(chats)); }, [chats]);

  /* helpers */
  const autoTitleFrom = (s: string) => {
    const clean = s.replace(/\s+/g, " ").trim();
    return clean.length <= 48 ? clean : clean.slice(0, 45) + "…";
  };

  /* RAG files refresh */
  const refreshFiles = useCallback(async (chatId?: string) => {
    const id = (chatId || activeId || "").trim();
    if (!id) return;
    try {
      const res = await fetch(`/rag/files?chatId=${encodeURIComponent(id)}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const list: Array<{ id: string; name: string }> = await res.json();
      setChats((prev) => prev.map((c) => (c.id === id ? { ...c, files: list } : c)));
    } catch {}
  }, [activeId]);
  useEffect(() => {
    window.refreshFiles = refreshFiles;
    return () => { if (window.refreshFiles === refreshFiles) delete window.refreshFiles; };
  }, [refreshFiles]);

  /* sidebar actions */
  const newChat = () => {
    const c: Chat = { id: crypto.randomUUID(), title: "New chat", messages: [], files: [], createdAt: now(), updatedAt: now() };
    setChats((xs) => [c, ...xs]); setActiveId(c.id);
  };
  const renameChat = (id: string) => {
    const title = prompt("Rename to:", chats.find((c) => c.id === id)?.title || "Untitled");
    if (title !== null) setChats((xs) => xs.map((c) => (c.id === id ? { ...c, title: title.trim() || "Untitled", updatedAt: now() } : c)));
  };
  const downloadChat = (id: string) => {
    const c = chats.find((x) => x.id === id); if (!c) return;
    const blob = new Blob([JSON.stringify(c, null, 2)], { type: "application/json" });
    const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = `${c.title || "chat"}.json`; a.click();
    URL.revokeObjectURL(a.href);
  };
  const deleteChat = (id: string) => {
    if (!confirm("Delete this chat?")) return;
    const rest = chats.filter((c) => c.id !== id);
    setChats(rest);
    if (activeId === id) setActiveId(rest[0]?.id || "");
  };

  /* model change */
  const onPickModel = async (m: string) => {
    setModelBusy(true);
    try { await selectModel(m); setModel(m); } catch {}
    finally { setModelBusy(false); }
  };

  /* send / stop */
  const [isStreaming, setIsStreaming] = useState(false);
  const [stopRequested, setStopRequested] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  const send = async () => {
    if (isStreaming || !activeId || !input.trim() || !model) return;

    const controller = new AbortController();
    abortRef.current = controller;
    setIsStreaming(true);
    setStopRequested(false);

    const firstUserText = input.trim();
    let user: Msg = { id: crypto.randomUUID(), role: "user", content: firstUserText };
    let assistant: Msg = { id: crypto.randomUUID(), role: "assistant", content: "", think: "", streaming: true };

    setChats(prev => {
      const idx = prev.findIndex(c => c.id === activeId);
      if (idx < 0) return prev;
      const c = prev[idx];
      const shouldAutoName = !c.title || /^new chat|untitled$/i.test(c.title);
      const titled = shouldAutoName ? autoTitleFrom(firstUserText) : c.title;
      const updated: Chat = { ...c, title: titled, messages: [...c.messages, user, assistant], updatedAt: now() };
      return prev.map((x,i) => i === idx ? updated : x);
    });
    setInput("");

    const existingBefore = (chats.find(c => c.id === activeId)?.messages || []) as Msg[];
    let acc = "", thinkAcc = "", inThink = false;

    const onToken = (token: string) => {
      if (stopRequested) return;
      const parts = token.split(/(<think>|<\/think>)/g);
      for (const p of parts) {
        if (p === "<think>") { inThink = true; continue; }
        if (p === "</think>") { inThink = false; continue; }
        if (inThink) thinkAcc += p; else acc += p;
      }
      setChats(prev => prev.map(c =>
        c.id === activeId
          ? { ...c, messages: [...existingBefore, user, { ...assistant, content: acc, think: thinkAcc, streaming: true }], updatedAt: now() }
          : c
      ));
    };

    let messages: ChatMessage[] = [...existingBefore, user] as unknown as ChatMessage[];
    const currentChat = chats.find(c => c.id === activeId);
    if ((currentChat?.files?.length || 0) > 0) {
      try {
        const hits = await ragQuery(user.content, activeId, 8);
        if (hits?.length) {
          const context = hits.join("\n---\n");
          messages = [{ role: "system", content: `Use ONLY the following context if relevant:\n${context}` }, ...messages];
        }
      } catch {}
    }

    try {
      await streamChat({ model, chatId: activeId, messages }, onToken, controller.signal);
    } catch (e: any) {
      if (e?.name !== "AbortError") acc += `\n> ⚠️ HTTP ${(e && e.status) || 500}`;
    } finally {
      setIsStreaming(false);
      setChats(prev => prev.map(c =>
        c.id === activeId
          ? { ...c, messages: [...existingBefore, user, { ...assistant, content: acc, think: thinkAcc, streaming: false }], updatedAt: now() }
          : c
      ));
    }
  };
  const stop = () => { setStopRequested(true); try { abortRef.current?.abort(); } catch {} setIsStreaming(false); };

  /* Mic */
  const toggleRec = async () => {
    if (micState === "recording") { try { recRef.current?.stop(); } catch {} return; }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mime =
        MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" :
        MediaRecorder.isTypeSupported("audio/webm") ? "audio/webm" : "audio/ogg";
      const mr = new MediaRecorder(stream, { mimeType: mime });
      recRef.current = mr;
      recChunks.current = [];
      mr.ondataavailable = (e) => e.data.size && recChunks.current.push(e.data);
      mr.onstop = async () => {
        setMicState("transcribing");
        const blob = new Blob(recChunks.current, { type: mime });
        try {
          const text = await transcribeMediaChunked(blob, 10 * 1024 * 1024);
          if (text) setInput((s) => (s ? s + " " + String(text) : String(text)));
        } catch { setToast("Transcription failed"); }
        finally {
          stream.getTracks().forEach((t) => t.stop());
          setMicState("");
          setTimeout(() => setToast(null), 1000);
        }
      };
      mr.start(); setMicState("recording");
    } catch { setToast("Microphone unavailable"); setTimeout(() => setToast(null), 1000); }
  };

  const onPickFile = async (f: File) => {
    const chatId = activeId;
    if (!f || !chatId) return;
    try {
      setToast(`Uploading ${f.name}…`);
      const isAudio = f.type.startsWith("audio/") || isMediaExt(f.name);
      const isVideo = f.type.startsWith("video/") || isMediaExt(f.name);
      if (isAudio || isVideo) {
        const transcript = await transcribeMediaChunked(f);
        const msg: Msg = { id: crypto.randomUUID(), role: "assistant", content: transcript || "(No speech detected)" };
        setChats((xs) => xs.map((c) => c.id === chatId ? { ...c, messages: [...c.messages, msg], updatedAt: now() } : c));
        setToast("Transcribed ✓");
      } else {
        await uploadRagFile(f, chatId);
        await refreshFiles(chatId);
        setToast("Indexed for RAG ✓");
      }
    } catch { setToast("Upload/transcribe failed"); }
    finally { setTimeout(() => setToast(null), 1200); }
  };
  const removeChip = async (fileId: string) => {
    if (!activeId) return;
    try { await deleteRagFile(fileId); } catch {}
    await refreshFiles(activeId);
  };

  useEffect(() => { if (activeId) refreshFiles(activeId).catch(() => {}); setToast(null); }, [activeId, refreshFiles]);

  /* export / delete all */
  const exportAll = () => {
    const blob = new Blob([JSON.stringify(chats, null, 2)], { type: "application/json" });
    const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = `ace_codex_chats_${Date.now()}.json`; a.click();
    URL.revokeObjectURL(a.href);
  };
  const deleteAll = () => { if (!confirm("Delete ALL chats?")) return; setChats([]); setActiveId(""); localStorage.removeItem(LS_CHATS); };

  /* Layout numbers */
  // ~10% narrower sidebar
  const COLLAPSED_W = 60;     // was 66
  const EXPANDED_W = 243;     // was 270
  const SIDEBAR_W = collapsed ? COLLAPSED_W : EXPANDED_W;

  const CONTENT_W = "60vw";
  const bottomMarginPx = 28;

  /* ---- Dynamic layout: make chat feed stop at composer top ---- */
  const headerRef = useRef<HTMLDivElement>(null);
  const composerWrapRef = useRef<HTMLDivElement>(null);
  const [chatAreaPx, setChatAreaPx] = useState<number | null>(null);

  const recomputeHeights = useCallback(() => {
    const headerH = headerRef.current?.getBoundingClientRect().height ?? 0;
    const composerH = composerWrapRef.current?.getBoundingClientRect().height ?? 0;
    const safety = 12; // small breathing room
    const h = Math.max(
      120,
      window.innerHeight - headerH - composerH - bottomMarginPx - safety
    );
    setChatAreaPx(h);
  }, [bottomMarginPx]);

  useEffect(() => {
    recomputeHeights();
    const onResize = () => recomputeHeights();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [recomputeHeights, collapsed, input, active?.files?.length]);

  return (
    <div
      className="app"
      style={{
        display:"grid",
        gridTemplateColumns: `${SIDEBAR_W}px 1fr`,
        transition:"grid-template-columns .25s ease"
      }}
    >
      <ThemeOverrides />

      {/* Sidebar */}
      <aside className="sidebar" style={{ width: SIDEBAR_W, borderRight:"1px solid var(--panel-border)" }}>
        <div className="sidebar__head">
          <span className="brand--header">{collapsed ? "A" : "ACE-Codex"}</span>
          <button className="collapse" onClick={() => setCollapsed((v) => !v)} title={collapsed ? "Expand" : "Collapse"} style={{ marginLeft:"auto", background:"transparent", border:"1px solid var(--panel-border)", borderRadius:12, color:"var(--surface-text)", padding:"4px 8px" }}>
            {collapsed ? "»" : "«"}
          </button>
        </div>

        <div className="sidebar__new">
          <button onClick={newChat} aria-label="New chat">{collapsed ? "+" : "+ New"}</button>
        </div>

        <div className="sidebar__list">
          {chats.map((c) => (
            <ChatRow
              key={c.id}
              chat={c}
              active={c.id === activeId}
              collapsed={collapsed}
              onSelect={setActiveId}
              onRename={renameChat}
              onDownload={downloadChat}
              onDelete={deleteChat}
            />
          ))}
        </div>

        <div className="sidebar__foot" style={{ borderTop:"1px solid var(--panel-border)", padding:10 }}>
          <div className="userpill" style={{ display:"flex", alignItems:"center", gap:10 }}>
            <div className="userpill__dot" style={{ width:28, height:28, borderRadius:999, display:"flex", alignItems:"center", justifyContent:"center", background:"rgba(0,0,0,.10)", color:"var(--surface-text)" }}>
              {(profile.name || "U").slice(0,1).toUpperCase()}
            </div>
            {!collapsed && <div className="userpill__name">{profile.name || "User"}</div>}
            <button className="userpill__menu" title="Settings" onClick={()=>setSettingsOpen(true)} style={{ marginLeft:"auto", background:"transparent", border:"none", color:"var(--surface-text)", cursor:"pointer" }}>…</button>
          </div>
        </div>
      </aside>

      {/* Main column */}
      <main className="main" style={{ paddingBottom: 0 }}>
        <div ref={headerRef} style={{ paddingLeft: 15 }}>
          <ModelPicker model={model} models={models} busy={modelBusy} onSelect={onPickModel} collapsed={collapsed} />
        </div>

        {/* Chat feed */}
        <div
          className="chatwrap"
          ref={chatWrapRef}
          style={{
            overflow:"auto",
            height: chatAreaPx ? `${chatAreaPx}px` : "calc(100vh - 190px)" /* fallback for first paint */
          }}
        >
          <div
            className="chatcol"
            style={{
              width: `min(1200px, ${CONTENT_W})`,
              margin: "0 auto",
              transition: "margin .25s ease"
            }}
          >
            {!active || active.messages.length === 0 ? (
              <div className="hero"><div className="hero__title">Start a conversation by choosing a model and typing below.</div></div>
            ) : (
              active.messages.map((m) => <MessageBubble key={m.id} role={m.role} content={m.content} think={m.think} />)
            )}
            <div ref={sentinelRef} style={{ height: 1 }} />
          </div>
        </div>

        {/* Composer — same width; fixed at bottom; centered to MAIN, not viewport */}
        <div
          className="chatcol"
          ref={composerWrapRef}
          style={{
            position: "fixed",
            // center relative to main column:  left = sidebar + half of remaining width
            left: `calc(${SIDEBAR_W}px + (100vw - ${SIDEBAR_W}px)/2)`,
            transform: `translateX(-50%)`,
            bottom: bottomMarginPx,
            width: `min(1200px, ${CONTENT_W})`,
            margin: 0,
            background: "transparent",
            zIndex: 5,
            transition: "left .25s ease"
          }}
        >
          {toast && <div className="toast">{toast}</div>}
          <Composer
            value={input}
            onChange={setInput}
            onSend={send}
            onStop={stop}
            onPickFile={onPickFile}
            toggleRec={toggleRec}
            micState={micState}
            isStreaming={isStreaming}
            fileChips={active?.files || []}
            onRemoveFile={removeChip}
          />
        </div>
      </main>

      {/* Mic status banner */}
      <MicBanner state={micState} bottom={Math.max(bottomMarginPx - 40, 6)} />

      {/* Jump to bottom button (only when scrolled up) */}
      {showScrollDown && (
        <button className="jump-bottom" aria-label="Jump to bottom" onClick={() => chatWrapRef.current?.scrollTo({ top: 1e9, behavior: "smooth" })}>↓</button>
      )}

      {settingsOpen && (
        <SettingsModal
          theme={theme}
          setTheme={setTheme}
          profile={profile}
          setProfile={setProfile}
          onExport={exportAll}
          onDeleteAll={deleteAll}
          onClose={()=>setSettingsOpen(false)}
        />
      )}
    </div>
  );
}
