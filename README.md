# Alumnx AI Career Agent

A WhatsApp-style AI agent for Alumnx AI Labs. Visitors ask about programs, or upload a resume and get matching jobs from the Alumnx portal. The Alumnx team gets a dashboard of what people ask, how they feel and what it costs.

- **Live app:** https://alumnx-career-agent.onrender.com
- **Dashboard:** https://alumnx-career-agent.onrender.com/dashboard (opens without a password)
- **Video:** https://www.loom.com/share/a70e6f8638d94fb4b25c05e9a38d3f78

![Architecture](docs/architecture.png)

## How it works

1. The chat sends each message to a FastAPI backend.
2. A Gemini agent reads the message and recent history, then picks a tool.
3. The tool searches the knowledge base, or calls the Alumnx Jobs MCP server.
4. The agent answers from the tool's result, or says it does not have the information.
5. After the reply, a smaller model labels the topic and sentiment for the dashboard.

| Tool | What it does |
| --- | --- |
| `search_knowledge_base` | Finds the best sections of the Alumnx document |
| `search_jobs` | Calls `search_jobs_by_keyword` on the portal |
| `match_resume_to_jobs` | Calls `search_jobs_by_resume` plus keyword searches, removes duplicates and ranks the jobs |

## Design decisions

| Decision | Why | Trade-off |
| --- | --- | --- |
| One agent with three tools | One place to debug, and fewer model calls than several agents | Would need splitting if the number of tools grew a lot |
| Split the document by heading, not by a fixed size | A fee table or schedule stays whole, and each chunk carries its heading | Depends on the document having good headings |
| Keyword search and meaning search together | Keywords catch exact fees and names. Meaning catches differently worded questions | One small embedding call per search |
| Each search result brings its parent section and first two subsections | Related facts sit one heading apart: fees in section 3, dates in 3.1 | A few more input tokens |
| No vector database | The document has only a few dozen sections, so an in-memory search is instant | Needs changing for thousands of documents |
| Read the live Google Doc every 6 hours | Alumnx can edit the document without a new deployment | A change can take up to 6 hours to show |
| A factual answer with no tool call is sent back once | Stops the model answering from its own memory | One extra model call when it happens |
| Job links come only from portal data | The model cannot invent a link | Jobs without a link are not shown |
| Job fit = 50% skills, 30% experience, 20% role | The model gives three scores and the code combines them, so the ranking can be explained | The weights are a judgement, not learned from data |
| Gemini 3.1 Flash-Lite for every step | Low cost, and one model to test and explain | `AGENT_MODEL` can be raised alone if the 30-question test shows weak answers |

## Cost and security

- Every model call is saved with its step, tokens and cost. Totals are shown per question, per conversation and on the dashboard. Prices are in `backend/app/llm.py`.
- When the free tier is used, the cost shown is what the same tokens would cost on the paid tier.
- Keys and the MCP link are environment variables. They never reach the browser or the logs.
- The Talent Hunt key goes through an Alumnx server that logs requests, so test with a made-up resume.
- `post_job` is blocked: only the two search tools are on the allowed list.
- Emails, phone numbers and links are removed from a resume before any model sees it. The file and its text are not saved, only a skills profile, which the user can delete.
- Each visitor has a random private token. Only its hash is stored, and nobody can open another visitor's chat.
- The dashboard is open for the evaluation. It hides emails, phone numbers and links in the questions it shows, and the chat tells visitors that questions appear there.
- There is a message limit per minute and a spending limit per day.

## Run it on your computer

You need Python 3.12 or newer and Node 22 or newer.

```bash
cp .env.example .env          # Windows: copy .env.example .env   then fill it in
python -m venv .venv
source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r backend/requirements-dev.txt
python evals/check_setup.py   # checks your key, the document and the jobs portal

cd frontend
npm install
npm run build
cd ../backend
uvicorn app.main:app --port 8000
```

Open http://localhost:8000, and http://localhost:8000/dashboard for the dashboard.

## Tests

```bash
cd backend && python -m pytest    # code tests with stand-in services, no key needed
python evals/run.py               # from the project folder: 31 real questions, uses your key
```

Five of the 31 questions have no answer in the document. The agent passes those only if it says so.

## Deploy on Render and Neon

1. Create a free Postgres project on Neon and copy its connection string.
2. Push this folder to a GitHub repository.
3. On Render, choose New, then Blueprint, and select the repository. Render reads `render.yaml`.
4. Paste the three values it asks for: `GEMINI_API_KEY`, `ALUMNX_MCP_URL` and `DATABASE_URL`.
5. Open `/api/health` on your live link. `meaning_search`, `gemini_key_set` and `jobs_link_set` should all be true.

A free Render service sleeps after 15 minutes without visitors, and the next visit takes about a minute to load.

## Known limits

- Chat history belongs to one browser. There is no login, so it does not follow a person to another device.
- Scanned resumes without readable text are not supported.
- Sentiment for unrated replies is a model's estimate, so the dashboard shows it apart from real feedback.
