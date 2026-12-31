import { useEffect, useState } from "react";
import { analytics, money, num, STAGES } from "./api.js";

const MOODS = [["Happy", "😊", "good"], ["Neutral", "😐", "mid"], ["Not happy", "🙁", "bad"]];
const pct = (v) => (v == null ? "–" : `${Math.round(v * 100)}%`);

function Tile({ label, value, note }) {
  return <div className="tile"><span>{label}</span><b>{value}</b>{note && <small>{note}</small>}</div>;
}

function Bars({ rows, tone }) {
  const max = Math.max(1, ...rows.map((r) => r.value));
  return <div className="bars">{rows.map((r) => (
    <div key={r.label} title={`${r.label}: ${r.value}`}><span>{r.label}</span><i><em className={r.tone || tone} style={{ width: `${(r.value / max) * 100}%` }} /></i><b>{num(r.value)}</b></div>
  ))}</div>;
}

function Moods({ data, empty }) {
  const total = Object.values(data).reduce((a, b) => a + b, 0);
  if (!total) return <p className="muted">{empty}</p>;
  return <Bars rows={MOODS.map(([k, icon, tone]) => ({ label: `${icon} ${k}`, value: data[k], tone }))} />;
}

function Daily({ rows, field, format }) {
  const max = Math.max(...rows.map((r) => r[field]));
  const label = (d) => new Date(d + "T00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short" });
  if (!max) return <p className="muted">Nothing in this period yet.</p>;
  return (
    <div className="daily">
      <span className="max">{format(max)}</span>
      <div className="cols">{rows.map((r) => (
        <div key={r.day} tabIndex={0} data-tip={`${label(r.day)}: ${format(r[field])}`}><em style={{ height: `${(r[field] / max) * 100}%` }} /></div>
      ))}</div>
      <div className="ends"><span>{label(rows[0].day)}</span><span>{label(rows[rows.length - 1].day)}</span></div>
    </div>
  );
}

const Mix = ({ data }) => {
  const parts = MOODS.filter(([k]) => data[k]);
  return parts.length ? parts.map(([k, icon]) => <span key={k} className="mix" title={k}>{icon} {data[k]}</span>) : <span className="muted">–</span>;
};

export default function Dashboard() {
  const [password, setPassword] = useState(() => { try { return sessionStorage.getItem("dash") || ""; } catch { return ""; } });
  const [draft, setDraft] = useState("");
  const [days, setDays] = useState(7);
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (!password) return;
    let live = true;
    const load = () => analytics(days, password).then((d) => {
      if (!live) return;
      setData(d); setError(null);
      try { sessionStorage.setItem("dash", password); } catch { /* ask again next time */ }
    }).catch((e) => {
      if (!live) return;
      setError(e.message);
      if (e.status === 401) { setPassword(""); setData(null); }
    });
    load();
    const t = setInterval(load, 30000);
    return () => { live = false; clearInterval(t); };
  }, [password, days]);

  if (!data) return (
    <form className="login" onSubmit={(e) => { e.preventDefault(); setError(null); setPassword(draft); }}>
      <h1>Alumnx dashboard</h1>
      <label>Password<input type="password" value={draft} onChange={(e) => setDraft(e.target.value)} autoFocus /></label>
      {error && <p className="bad-text" role="alert">{error}</p>}
      <button className="primary" disabled={!draft || (!!password && !error)}>{password && !error ? "Opening" : "Open dashboard"}</button>
      <a href="/">Back to chat</a>
    </form>
  );

  const t = data.totals;
  return (
    <div className="dash">
      <header>
        <div><h1>Assistant dashboard</h1><a href="/">Open chat</a></div>
        <div className="range" role="group" aria-label="Period">{[1, 7, 30].map((d) => <button key={d} aria-pressed={d === days} onClick={() => setDays(d)}>{d === 1 ? "24 hours" : `${d} days`}</button>)}</div>
      </header>
      {error && <p className="bad-text" role="alert">{error}</p>}

      <div className="tiles">
        <Tile label="Conversations" value={num(t.conversations)} />
        <Tile label="Questions" value={num(t.questions)} note={t.median_seconds && `Typical reply ${t.median_seconds.toFixed(1)}s`} />
        <Tile label="Satisfaction" value={pct(t.satisfaction)} note={t.rated ? `Happy, out of ${t.rated} rated by users` : "No ratings yet"} />
        <Tile label="Answered" value={pct(t.answered_rate)} note="Judged by AI" />
        <Tile label="Total cost" value={money(t.cost_usd)} note={`${num(t.input_tokens)} tokens in, ${num(t.output_tokens)} out`} />
        <Tile label="Cost per question" value={money(t.cost_per_question)} note={`${money(t.cost_per_conversation)} per conversation`} />
      </div>

      <div className="grid">
        <section><h2>What users told us</h2><p className="muted">Feedback buttons, chosen by the user</p><Moods data={data.human_feedback} empty="No one has rated a reply yet." /></section>
        <section><h2>What AI estimates</h2><p className="muted">Only for replies the user did not rate</p><Moods data={data.ai_sentiment} empty="No unrated replies in this period." /></section>
        <section><h2>What people ask about</h2>{data.topics.length ? <Bars tone="one" rows={data.topics.map((x) => ({ label: x.topic, value: x.count }))} /> : <p className="muted">No questions yet.</p>}</section>
        <section><h2>Questions the assistant could not answer</h2><p className="muted">Add these to the knowledge base</p>
          {data.unanswered.length ? <ul className="gaps">{data.unanswered.map((q, i) => <li key={i}>{q.question}<span className="muted">{q.topic}</span></li>)}</ul> : <p className="muted">None in this period.</p>}</section>
        <section><h2>Questions per day</h2><Daily rows={data.per_day} field="questions" format={num} /></section>
        <section><h2>Cost per day</h2><Daily rows={data.per_day} field="cost_usd" format={money} /></section>
      </div>

      <section className="wide"><h2>Tokens and cost by step</h2><div className="scroll"><table>
        <thead><tr><th>Step</th><th>Calls</th><th>Tokens in</th><th>Tokens out</th><th>Cost</th></tr></thead>
        <tbody>{data.stages.map((s) => <tr key={s.stage}><td>{STAGES[s.stage] || s.stage}</td><td>{num(s.calls)}</td><td>{num(s.input_tokens)}</td><td>{num(s.output_tokens)}</td><td>{money(s.cost_usd)}</td></tr>)}</tbody>
      </table></div></section>
      <section className="wide"><h2>Conversations</h2><div className="scroll"><table>
        <thead><tr><th>First message</th><th>Questions</th><th>User feedback</th><th>AI estimate</th><th>Tokens</th><th>Cost</th><th>Last active</th></tr></thead>
        <tbody>{data.chats.map((c) => <tr key={c.id}><td className="first">{c.title}</td><td>{c.questions}</td><td className="l"><Mix data={c.human} /></td><td className="l"><Mix data={c.ai} /></td><td>{num(c.tokens)}</td><td>{money(c.cost_usd)}</td><td>{new Date(c.last_at).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })}</td></tr>)}</tbody>
      </table></div></section>
    </div>
  );
}
