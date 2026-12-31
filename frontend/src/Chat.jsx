import { useEffect, useRef, useState } from "react";
import { api, money, num, STAGES } from "./api.js";

const STARTERS = ["Which program suits a fresher?", "What are the fees and dates?", "What does an FDE do?", "Show me Python jobs"];
const time = (iso) => new Date(iso).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
const day = (iso) => {
  const d = new Date(iso);
  return d.toDateString() === new Date().toDateString() ? time(iso) : d.toLocaleDateString("en-IN", { day: "numeric", month: "short" });
};

function inline(text) {
  return text.split(/(\*\*[^*\n]+\*\*|\*[^*\n]+\*|https?:\/\/[^\s)]+[^\s).,!?])/g).map((p, i) => {
    if (/^\*{1,2}[^*]/.test(p) && p.endsWith("*")) return <strong key={i}>{p.replace(/^\*+|\*+$/g, "")}</strong>;
    if (/^https?:\/\//.test(p)) return <a key={i} href={p} target="_blank" rel="noopener noreferrer">{p}</a>;
    return p;
  });
}

function Text({ children }) {
  const blocks = [];
  for (const line of children.split("\n")) {
    const item = line.match(/^\s*(?:[-•*]|(\d+)[.)])\s+(.*)/);
    const last = blocks[blocks.length - 1];
    if (item) {
      const type = item[1] ? "ol" : "ul";
      if (last?.type === type) last.items.push(item[2]);
      else blocks.push({ type, items: [item[2]] });
    } else if (line.trim()) blocks.push({ type: "p", text: line });
  }
  return blocks.map((b, i) => b.type === "p" ? <p key={i}>{inline(b.text)}</p>
    : <b.type key={i}>{b.items.map((t, j) => <li key={j}>{inline(t)}</li>)}</b.type>);
}

function Job({ job }) {
  return (
    <a className="job" href={job.link} target="_blank" rel="noopener noreferrer">
      <span className="job-top"><b>{job.title}</b>{job.fit != null && <span className="fit">{job.fit}% fit</span>}</span>
      <span className="muted">{[job.company, job.location, job.experience].filter(Boolean).join(" · ")}</span>
      {job.reason && <span>{job.reason}</span>}
      {job.gap && <span className="muted">Gap: {job.gap}</span>}
      <span className="job-link">View job</span>
    </a>
  );
}

function Details({ m }) {
  const u = m.usage;
  if (!u?.stages.length) return null;
  return (
    <details className="details">
      <summary>{num(u.input_tokens + u.output_tokens)} tokens, {money(u.cost_usd)}</summary>
      <table>
        <thead><tr><th>Step</th><th>In</th><th>Out</th><th>Cost</th></tr></thead>
        <tbody>{u.stages.map((s) => (
          <tr key={s.stage}><td>{STAGES[s.stage] || s.stage}</td><td>{num(s.input_tokens)}</td><td>{num(s.output_tokens)}</td><td>{money(s.cost_usd)}</td></tr>
        ))}</tbody>
      </table>
      {m.sources.length > 0 && <p className="muted">Read from: {m.sources.map((s) => s.split(" > ").pop().replace(/^[\d.]+\s*/, "")).join("; ")}</p>}
    </details>
  );
}

function Feedback({ m, onRate }) {
  return (
    <div className="rate" role="group" aria-label="Rate this reply">
      {[["Happy", "😊"], ["Neutral", "😐"], ["Not happy", "🙁"]].map(([v, icon]) => (
        <button key={v} aria-pressed={m.feedback === v} onClick={() => onRate(m, m.feedback === v ? null : v)}><span aria-hidden="true">{icon}</span> {v}</button>
      ))}
    </div>
  );
}

export default function Chat() {
  const [chats, setChats] = useState([]);
  const [id, setId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [usage, setUsage] = useState(null);
  const [resume, setResume] = useState(null);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(null); // text shown while waiting
  const [error, setError] = useState(null);
  const [showList, setShowList] = useState(false);
  const end = useRef(null), file = useRef(null), box = useRef(null), current = useRef(null);

  const refresh = async () => setChats(await api("/conversations"));

  async function open(cid) {
    current.current = cid;
    setId(cid); setShowList(false); setError(null); setMessages([]); setUsage(null);
    if (!cid) return;
    const c = await api(`/conversations/${cid}`);
    if (current.current !== cid) return;
    setMessages(c.messages); setUsage(c.usage);
  }

  useEffect(() => {
    (async () => {
      try {
        const list = await api("/conversations");
        setChats(list);
        setResume((await api("/me")).resume);
        if (list[0]) await open(list[0].id);
      } catch (e) { setError(e.message); }
    })();
  }, []);

  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [messages, busy]);

  async function run(shown, waiting, request, restore) {
    if (busy) return;
    setError(null); setBusy(waiting);
    const temp = { id: "temp", role: "user", text: shown, created_at: new Date().toISOString(), jobs: [], sources: [] };
    setMessages((ms) => [...ms, temp]);
    let cid = id;
    try {
      if (!cid) { cid = (await api("/conversations", { method: "POST" })).id; setId(cid); current.current = cid; }
      const r = await request(cid);
      if (current.current === cid) {
        setMessages((ms) => [...ms.filter((m) => m.id !== "temp"), r.user, r.agent]);
        setUsage(r.usage);
      }
      return true;
    } catch (e) {
      if (current.current === cid) { setMessages((ms) => ms.filter((m) => m.id !== "temp")); setError(e.message); restore?.(); }
    } finally {
      setBusy(null);
      refresh().catch(() => {});
      box.current?.focus();
    }
  }

  function send(text) {
    text = text.trim();
    if (!text || busy) return;
    setDraft("");
    run(text, "Typing", (cid) => api(`/conversations/${cid}/messages`, { method: "POST", json: { text } }), () => setDraft(text));
  }

  async function upload(f) {
    if (!f) return;
    if (f.size > 5e6) return setError("Please upload a file smaller than 5 MB.");
    const form = new FormData();
    form.append("file", f);
    const ok = await run("Uploading resume", "Reading your resume and checking jobs", (cid) => api(`/conversations/${cid}/resume`, { method: "POST", form }));
    if (ok) setResume((await api("/me")).resume);
  }

  async function rate(m, value) {
    const set = (v) => setMessages((ms) => ms.map((x) => (x.id === m.id ? { ...x, feedback: v } : x)));
    set(value);
    try { await api(`/messages/${m.id}/feedback`, { method: "POST", json: { value } }); } catch (e) { set(m.feedback); setError(e.message); }
  }

  async function remove(c) {
    if (!confirm(`Delete the chat "${c.title}"? This cannot be undone.`)) return;
    try {
      await api(`/conversations/${c.id}`, { method: "DELETE" });
      if (c.id === id) await open(null);
      await refresh();
    } catch (e) { setError(e.message); }
  }

  async function forgetResume() {
    if (!confirm("Remove your saved skills profile?")) return;
    try { await api("/resume", { method: "DELETE" }); setResume(null); } catch (e) { setError(e.message); }
  }

  return (
    <div className={`app ${showList ? "list-open" : ""}`}>
      <aside aria-label="Chats">
        <header><h1>Chats</h1><button className="new" onClick={() => { open(null); box.current?.focus(); }}>New chat</button></header>
        <nav>
          {chats.map((c) => (
            <div key={c.id} className={`chat-row ${c.id === id ? "on" : ""}`}>
              <button onClick={() => open(c.id).catch((e) => setError(e.message))}><span className="title">{c.title}</span><span className="muted">{day(c.updated_at)}</span></button>
              <button className="x" aria-label={`Delete chat: ${c.title}`} onClick={() => remove(c)}>×</button>
            </div>
          ))}
          {!chats.length && <p className="muted pad">Your chats will be saved here.</p>}
        </nav>
        <footer>
          {resume
            ? <><b>Your skills profile</b><span className="muted">{resume.headline}</span><button className="text" onClick={forgetResume}>Remove it</button></>
            : <span className="muted">Attach a resume to get job matches. Only a skills profile is saved, never the file.</span>}
          <span className="muted">Questions are shown on the <a href="/dashboard">dashboard</a>, so don't share private details.</span>
        </footer>
      </aside>

      <main>
        <header className="bar">
          <button className="back" onClick={() => setShowList(true)} aria-label="Show chats">‹</button>
          <span className="avatar" aria-hidden="true">A</span>
          <div><b>Alumnx Assistant</b><span>{busy ? `${busy}…` : "AI assistant for programs and jobs"}</span></div>
          {usage?.stages.length > 0 && <span className="total" title="Total for this chat">{num(usage.input_tokens + usage.output_tokens)} tokens<br />{money(usage.cost_usd)}</span>}
        </header>

        <section className="thread" aria-live="polite">
          {!messages.length && !busy && (
            <div className="hello">
              <h2>Find your next step in AI</h2>
              <p>Ask about Alumnx programs, or attach your resume to see jobs that fit you.</p>
              <div className="starters">{STARTERS.map((s) => <button key={s} onClick={() => send(s)}>{s}</button>)}</div>
              <button className="primary" onClick={() => file.current.click()}>Attach resume (PDF or Word)</button>
            </div>
          )}
          {messages.map((m) => (
            <div key={m.id} className={`row ${m.role}`}>
              <div className="bubble">
                <Text>{m.text}</Text>
                {m.jobs.map((j) => <Job key={j.link} job={j} />)}
                <span className="time">{time(m.created_at)}</span>
              </div>
              {m.role === "agent" && <div className="under"><Feedback m={m} onRate={rate} /><Details m={m} /></div>}
            </div>
          ))}
          {busy && <div className="row agent"><div className="bubble typing" role="status">{busy}<i /><i /><i /></div></div>}
          <div ref={end} />
        </section>

        {error && <div className="error" role="alert">{error}<button aria-label="Close" onClick={() => setError(null)}>×</button></div>}
        <form className="compose" onSubmit={(e) => { e.preventDefault(); send(draft); }}>
          <input ref={file} type="file" accept=".pdf,.docx" hidden onChange={(e) => { upload(e.target.files[0]); e.target.value = ""; }} />
          <button type="button" className="clip" aria-label="Attach resume" title="Attach resume (PDF or Word)" disabled={!!busy} onClick={() => file.current.click()}>
            <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="m20 11-8.500 8.500a5 5 0 0 1-7-7L13 4a3.300 3.300 0 0 1 4.700 4.700l-8.500 8.500a1.700 1.700 0 0 1-2.400-2.400L14.500 7" /></svg>
          </button>
          <textarea ref={box} rows={1} value={draft} maxLength={2000} placeholder="Type a message" aria-label="Message"
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(draft); } }} />
          <button className="send" aria-label="Send" disabled={!draft.trim() || !!busy}><svg viewBox="0 0 24 24" width="22" height="22" fill="currentColor"><path d="M3 20.500 21.500 12 3 3.500V10l12 2-12 2z" /></svg></button>
        </form>
      </main>
    </div>
  );
}
