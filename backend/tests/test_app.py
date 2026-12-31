import io
from datetime import date
from types import SimpleNamespace

import fakes
import pytest
from docx import Document
from fastapi.testclient import TestClient

from app import config, jobs, llm, resume
from app.agent import remove_unknown_links
from app.kb import kb, split_markdown
from app.main import app

RESUME = """Asha Test
asha@example.com | +91 98765 43210 | linkedin.com/in/asha
Education: B.Tech Computer Science 2022 - 2026
Skills: Java, Spring Boot, Python, SQL, React
Experience: Software intern, built REST APIs and dashboards for a school project."""


def docx_bytes(text=RESUME):
    d, buf = Document(), io.BytesIO()
    for line in text.splitlines():
        d.add_paragraph(line)
    d.save(buf)
    return buf.getvalue()


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        for _ in range(100):
            if c.get("/api/health").json()["meaning_search"]:
                break
            import time; time.sleep(0.05)
        yield c


@pytest.fixture
def user(client):
    return {"Authorization": "Bearer " + client.post("/api/visitor").json()["token"]}


@pytest.fixture
def chat(client, user):
    return client.post("/api/conversations", headers=user).json()["id"]


def ask(client, user, chat, text):
    r = client.post(f"/api/conversations/{chat}/messages", headers=user, json={"text": text})
    assert r.status_code == 200, r.text
    return r.json()


def test_kb_loaded_with_both_searches(client):
    h = client.get("/api/health").json()
    assert h["knowledge_base_sections"] >= 5 and h["meaning_search"]


def test_chunks_keep_headings_and_drop_images():
    chunks = split_markdown((fakes.Path(__file__).with_name("kb_sample.md")).read_text())
    week = next(c for c in chunks if "How the week" in c["title"])
    assert week["title"] == "3.  Our programs and curriculum > 3.1  Accelerator > How the week works"
    assert not any("base64" in c["text"] or "**" in c["text"] or "\\" in c["text"] for c in chunks)


def test_long_table_repeats_header():
    md = "# T\n| Name | Fee |\n| --- | --- |\n" + "\n".join(f"| row {i} {'x' * 90} | {i} |" for i in range(60))
    chunks = split_markdown(md)
    assert len(chunks) > 1 and all(c["text"].startswith("| Name | Fee |") for c in chunks)


def test_answer_uses_kb_and_removes_invented_link(client, user, chat):
    a = ask(client, user, chat, "What are the fees?")["agent"]
    assert "20,060" in a["text"] and "invented" not in a["text"]
    assert a["sources"]


def test_answer_without_a_tool_is_sent_back(client, user, chat):
    a = ask(client, user, chat, "Answer without tool: what is the fee?")["agent"]
    assert "99 dollars" not in a["text"] and a["sources"]


def test_thought_signature_is_returned(client, user, chat):
    ask(client, user, chat, "What are the fees?")
    body = [r["body"] for r in fakes.state["requests"] if r["method"] == "generateContent" and "tools" in r["body"]][-1]
    assert any(p.get("thoughtSignature") for c in body["contents"] for p in c["parts"])


def test_tokens_and_cost_per_question_and_chat(client, user, chat):
    r1, r2 = ask(client, user, chat, "What are the fees?"), ask(client, user, chat, "And the dates?")
    u = r1["agent"]["usage"]
    assert {s["stage"] for s in u["stages"]} == {"agent_plan", "agent_answer", "kb_search"}
    assert u["input_tokens"] > 3000 and u["cost_usd"] > 0
    assert r2["usage"]["cost_usd"] > r2["agent"]["usage"]["cost_usd"]


def test_history_is_kept_and_sent_to_the_model(client, user, chat):
    ask(client, user, chat, "What are the fees?")
    ask(client, user, chat, "And the dates?")
    assert len(client.get(f"/api/conversations/{chat}", headers=user).json()["messages"]) == 4
    body = [r["body"] for r in fakes.state["requests"] if "tools" in r["body"]][-1]
    assert body["contents"][0]["parts"][0]["text"] == "What are the fees?"


def test_resume_to_jobs(client, user, chat):
    r = client.post(f"/api/conversations/{chat}/resume", headers=user, files={"file": ("cv.docx", docx_bytes())})
    assert r.status_code == 200, r.text
    found = r.json()["agent"]["jobs"]
    titles = [j["title"] for j in found]
    assert "Python Developer" in titles and "Senior Data Engineer" not in titles and "Bad link job" not in titles
    assert len(titles) == len(set(titles)) and all(j["link"].startswith("https://") for j in found)
    assert [j["fit"] for j in found] == sorted((j["fit"] for j in found), reverse=True)
    sent = str(fakes.state["requests"])
    assert "asha@example.com" not in sent and "98765 43210" not in sent
    assert client.get("/api/me", headers=user).json()["resume"]
    # A new chat still knows the resume
    other = client.post("/api/conversations", headers=user).json()["id"]
    assert ask(client, user, other, "Which roles suit me?")["agent"]["jobs"]
    client.delete("/api/resume", headers=user)
    assert client.get("/api/me", headers=user).json()["resume"] is None


def test_pdf_resume():
    from fpdf import FPDF
    pdf = FPDF(); pdf.add_page(); pdf.set_font("helvetica", size=11); pdf.multi_cell(0, 6, RESUME)
    assert "Spring Boot" in resume.extract_text(bytes(pdf.output()))


@pytest.mark.parametrize("data", [b"hello", b"%PDF-1.4 broken", b"PK broken"])
def test_bad_files_get_a_clear_message(client, user, chat, data):
    r = client.post(f"/api/conversations/{chat}/resume", headers=user, files={"file": ("x.pdf", data)})
    assert r.status_code == 422 and len(r.json()["detail"]) > 20


def test_not_a_resume(client, user, chat):
    r = client.post(f"/api/conversations/{chat}/resume", headers=user, files={"file": ("x.docx", docx_bytes("A poem about rain. " * 20))})
    assert r.status_code == 422 and "does not look like a resume" in r.json()["detail"]


def test_contacts_removed_but_years_kept():
    t = resume.remove_contacts(RESUME)
    assert "[email]" in t and "[phone]" in t and "2022 - 2026" in t


def test_post_job_is_blocked():
    import asyncio
    with pytest.raises(PermissionError):
        asyncio.run(jobs.call_tool([("post_job", "x", [])]))
    assert fakes.state["post_job_calls"] == 0


def test_jobs_portal_down_is_explained(client, user, chat, monkeypatch):
    monkeypatch.setattr(config, "ALUMNX_MCP_URL", "http://127.0.0.1:9/mcp")
    jobs._cache.clear()
    a = ask(client, user, chat, "Show python jobs")["agent"]
    assert a["jobs"] == [] and "not available" in a["text"]


def test_job_text_formats():
    item = lambda t: SimpleNamespace(structured_content=None, content=[SimpleNamespace(text=t)])
    md = jobs.parse_result(item("1. [Data Analyst](https://a.in/1)\n2. [ML Engineer](https://a.in/2)"))
    assert [j["title"] for j in md] == ["Data Analyst", "ML Engineer"]
    plain = jobs.parse_result(item("1. **Data Analyst**\nCompany: Foo\nLink: https://a.in/1\n\n2. **QA**\nCompany: Bar\nLink: https://a.in/2"))
    assert [(j["title"], j["company"]) for j in plain] == [("Data Analyst", "Foo"), ("QA", "Bar")]
    nested = SimpleNamespace(structured_content={"result": '[{"jobTitle":"Dev","applyUrl":"https://a.in/3"}]'},
                             content=[SimpleNamespace(text='[{"jobTitle":"Dev","applyUrl":"https://a.in/3"}]')])
    assert jobs.parse_result(nested)[0]["title"] == "Dev"


def test_tool_arguments_follow_the_schema():
    f = jobs.pick_arguments
    assert f("search_jobs_by_keyword", {"properties": {"limit": {}, "keyword": {"type": "string"}}}, "python", []) == {"keyword": "python"}
    assert f("search_jobs_by_resume", {"properties": {"skills": {"type": "array"}}}, "text", ["Java"]) == {"skills": ["Java"]}
    with pytest.raises(jobs.JobsUnavailable):
        f("search_jobs_by_keyword", {"properties": {"q": {}, "user": {}}, "required": ["q", "user"]}, "x", [])


def test_fallback_model_when_busy(client, user, chat, monkeypatch):
    monkeypatch.setattr(config, "AGENT_MODEL", "gemini-3.8-flash")
    fakes.state["fail_models"] = {config.AGENT_MODEL}
    try:
        assert "20,060" in ask(client, user, chat, "What are the fees?")["agent"]["text"]
        fakes.state["fail_models"] = {config.AGENT_MODEL, config.LITE_MODEL}
        assert "can't answer right now" in ask(client, user, chat, "What are the fees?")["agent"]["text"]
    finally:
        fakes.state["fail_models"] = set()


def test_other_people_cannot_read_or_rate_my_chat(client, user, chat):
    mid = ask(client, user, chat, "What are the fees?")["agent"]["id"]
    other = {"Authorization": "Bearer " + client.post("/api/visitor").json()["token"]}
    assert client.get(f"/api/conversations/{chat}", headers=other).status_code == 404
    assert client.post(f"/api/messages/{mid}/feedback", headers=other, json={"value": "Happy"}).status_code == 404
    assert client.get("/api/conversations").status_code == 401


def test_dashboard_separates_human_and_ai(client, user, chat):
    before = client.get("/api/analytics").json()
    mid = ask(client, user, chat, "This is wrong, what are the fees?")["agent"]["id"]
    mid_state = client.get("/api/analytics").json()
    assert mid_state["ai_sentiment"]["Not happy"] == before["ai_sentiment"]["Not happy"] + 1
    client.post(f"/api/messages/{mid}/feedback", headers=user, json={"value": "Happy"})
    after = client.get("/api/analytics").json()
    assert after["human_feedback"]["Happy"] == before["human_feedback"]["Happy"] + 1
    assert after["ai_sentiment"] == before["ai_sentiment"]  # a rated reply leaves the AI estimate


def test_limits(client, user, chat, monkeypatch):
    monkeypatch.setattr(config, "MESSAGES_PER_MINUTE", 1)
    ask(client, user, chat, "Hi")
    url = f"/api/conversations/{chat}/messages"
    assert client.post(url, headers=user, json={"text": "Hi"}).status_code == 429
    monkeypatch.setattr(config, "MESSAGES_PER_MINUTE", 100)
    monkeypatch.setattr(config, "DAILY_BUDGET_USD", 0.0)
    assert client.post(url, headers=user, json={"text": "Hi"}).status_code == 503


def test_prices_change_on_new_year():
    assert llm.cost_usd("gemini-3.8-flash", 1_000_000, 0, date(2026, 12, 31)) == 0.75
    assert llm.cost_usd("gemini-3.8-flash", 1_000_000, 1_000_000, date(2027, 1, 1)) == 9.0


def test_link_filter():
    assert remove_unknown_links("See https://alumnx.com/jobs. Bye", "alumnx.com/jobs") == "See https://alumnx.com/jobs. Bye"
    assert "evil" not in remove_unknown_links("[x](https://evil.example/a)", "alumnx.com/jobs")


def test_portal_field_names():
    job = jobs._to_job({"jobTitle": "AI Intern", "jobContent": "Python and RAG", "minExperience": 0, "maxExperience": 1,
                        "companyName": "Foo", "requiredSkills": ["Python"], "applyLink": "https://a.in/1"})
    assert job["experience"] == "0 to 1 years" and job["description"] == "Python and RAG" and job["company"] == "Foo"
    args = jobs.pick_arguments("search_jobs_by_resume", {"properties": {"resumeText": {"type": "string"}, "topN": {"type": "number"}}}, "cv", [])
    assert args == {"resumeText": "cv", "topN": 15}


def test_portal_text_format():
    item = lambda t: SimpleNamespace(structured_content=None, content=[SimpleNamespace(text=t)])
    one = """Found 2 jobs:

1. **AI Automation Engineer at DataBeat**
   Experience: 0-3 yrs | Location: Hyderabad, India | India | Skills: Python, SQL, LangChain, FastAPI
   Link: https://alumnx.com/jobs/a1

2. **Trainee - AI (Freshers) at YASH Technologies**
   Experience: Fresher | Location: Bengaluru, India | Skills: Python, RAG
   Link: https://alumnx.com/jobs/a2"""
    a, b = jobs.parse_result(item(one))
    assert (a["title"], a["company"], a["experience"], a["location"]) == ("AI Automation Engineer", "DataBeat", "0-3 yrs", "Hyderabad, India")
    assert a["skills"].endswith("FastAPI") and b["title"] == "Trainee - AI (Freshers)" and b["link"].endswith("a2")
    two = "Here are jobs:\n- [AI Engineer Intern (Content Engine)](https://alumnx.com/jobs/b1) - Foo Labs, Remote, Python\n- [ML Engineer](https://alumnx.com/jobs/b2) - Bar"
    c, d = jobs.parse_result(item(two))
    assert c["title"] == "AI Engineer Intern (Content Engine)" and "Foo Labs" in c["description"] and d["title"] == "ML Engineer"
    three = "**Dev at Foo**\nSkills: Java\n\nApply: https://a.in/1\n\n**QA at Bar**\n\nApply: https://a.in/2"
    assert [(j["title"], j["company"]) for j in jobs.parse_result(item(three))] == [("Dev", "Foo"), ("QA", "Bar")]


def test_section_introduction_comes_with_subsection(client):
    import asyncio
    hits = asyncio.run(kb.search("How the week works live session", llm.Meter(), 1))
    assert "How the week" in hits[0]["title"] and any("18 Jan" in h["text"] for h in hits)


def test_fee_section_brings_the_program_dates(client):
    import asyncio
    hits = asyncio.run(kb.search("fee per participant standard placement support GST", llm.Meter(), 1))
    assert "20,060" in hits[0]["text"] and any("18 Jan" in h["text"] for h in hits)


def test_real_portal_layout():
    text = """Here are jobs matching your resume's skills and experience:

1. **AI Automation Engineer** at DataBeat
   Experience: 0-3 yrs | Location: Hyderabad, India | India | Skills: Python, SQL
   Apply: https://alumnx.com/jobs/7896e8d9"""
    j = jobs.parse_result(SimpleNamespace(structured_content=None, content=[SimpleNamespace(text=text)]))[0]
    assert (j["title"], j["company"], j["experience"], j["skills"]) == ("AI Automation Engineer", "DataBeat", "0-3 yrs", "Python, SQL")


def test_open_dashboard_hides_contact_details(client, user, chat):
    ask(client, user, chat, "Fees? Mail me at asha@example.com or +91 98765 43210")
    text = client.get("/api/analytics").text
    assert "Mail me" in text and "asha@example.com" not in text and "98765" not in text
