let token = null;
try { token = localStorage.getItem("visitor"); } catch { /* storage blocked: the chat lasts for this visit only */ }

async function read(res) {
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = typeof body.detail === "string" ? body.detail : "Something went wrong. Please try again.";
    throw Object.assign(new Error(detail), { status: res.status });
  }
  return body;
}

async function newVisitor() {
  token = (await read(await fetch("/api/visitor", { method: "POST" }))).token;
  try { localStorage.setItem("visitor", token); } catch { /* see above */ }
}

export async function api(path, { method = "GET", json, form } = {}, retry = true) {
  if (!token) await newVisitor();
  const headers = { Authorization: `Bearer ${token}` };
  if (json) headers["Content-Type"] = "application/json";
  let res;
  try {
    res = await fetch(`/api${path}`, { method, headers, body: form || (json && JSON.stringify(json)) });
  } catch {
    throw new Error("No connection. Check your internet and try again.");
  }
  if (res.status === 401 && retry) {
    await newVisitor();
    return api(path, { method, json, form }, false);
  }
  return read(res);
}

export async function analytics(days, password) {
  return read(await fetch(`/api/analytics?days=${days}`, { headers: { "X-Dashboard-Password": password } }));
}

export const money = (v) => (v == null ? "–" : v === 0 ? "$0" : v < 0.00001 ? "<$0.00001" : v < 0.01 ? `$${v.toFixed(5)}` : `$${v.toFixed(3)}`);
export const num = (v) => (v ?? 0).toLocaleString("en-IN");
export const STAGES = {
  agent_plan: "Choosing a tool", agent_answer: "Writing the answer", kb_search: "Knowledge base search",
  resume_profile: "Reading the resume", job_ranking: "Ranking jobs", evaluation: "Topic and sentiment", kb_indexing: "Indexing the knowledge base",
};
