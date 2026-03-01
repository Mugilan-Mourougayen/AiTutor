# Learning Chat MVP (React + Flask)

This project is a topic-locked learning chat app MVP.

## What is included

- Backend: single-file Flask app in `app.py`
- Frontend: React (Vite) in `frontend/`
- Topic lock policy with decisions: `ALLOW`, `REDIRECT`, `REFUSE`
- Speech input flow (Speechmatics STT endpoint with fallback stub)
- Assistant audio output flow (Vapi TTS endpoint with fallback stub)
- YouTube helper (LangChain + SerpAPIWrapper, with fallback)
- Allowed-domain scraper teacher (requests + BeautifulSoup)
- Quiz generation and grading (levels 1/2/3)
- Memory upsert/fetch layer for backboard.io (+ local cache)

## Backend structure

- `app.py`: Flask routes + orchestration logic
- `services/content_discovery.py`: blog discovery/scraping/recommendation pipeline (RSS fetch, topic filtering, extractability checks)
- `services/audio_pipeline.py`: Speechmatics STT + realtime token + Vapi/OpenAI TTS integration
- `services/quiz_engine.py`: quiz generation and grading logic
- `services/reporting.py`: report formatting + PDF/Markdown payload builders

## Environment variables

Create `.env` (or export in shell):

```bash
SPEECHMATICS_API_KEY=
VAPI_API_KEY=
SERPAPI_API_KEY=
BACKBOARD_API_KEY=
BACKBOARD_BASE_URL=https://api.backboard.io/v1/memory
OPENAI_API_KEY=
OPENAI_MODEL=gpt-4o-mini
OPENAI_EMBED_MODEL=text-embedding-3-small
TOPIC_SIMILARITY_THRESHOLD=0.52
NOTION_API_KEY=
NOTION_DATABASE_ID=
NOTION_PARENT_PAGE_ID=
NOTION_VERSION=2022-06-28
SUPABASE_URL=
SUPABASE_SERVICE_ROLE_KEY=
VITE_SUPABASE_URL=
VITE_SUPABASE_ANON_KEY=
PORT=5000
BLOG_RSS_FEEDS=https://dev.to/feed,https://www.freecodecamp.org/news/rss/,https://hnrss.org/frontpage
```

Notes:
- `OPENAI_API_KEY` is optional and only used for richer LangChain responses/summaries/quizzes.
- `OPENAI_API_KEY` also enables semantic + LLM topic guardrail fallback.
- If `SPEECHMATICS_API_KEY` is missing, `/api/stt` and `/api/stt/token` return explicit errors.
- If `VAPI_API_KEY` is missing, TTS returns a clearly marked stub audio payload.
- For Notion export, set `NOTION_API_KEY` plus either `NOTION_DATABASE_ID` or `NOTION_PARENT_PAGE_ID`.
- Supabase persistence uses backend `SUPABASE_URL` + `SUPABASE_SERVICE_ROLE_KEY`, and frontend auth uses `VITE_SUPABASE_URL` + `VITE_SUPABASE_ANON_KEY`.
- Blog recommendations now enforce first-party RSS links only (feed domain must match post domain), so aggregator outbound links are excluded.

## Backend setup/run

```bash
python -m venv .venv
.venv\Scripts\activate
pip install flask flask-cors requests beautifulsoup4 feedparser trafilatura langchain langchain-community langchain-openai
python app.py
```

Backend runs at `http://localhost:5000`.

## Frontend setup/run

```bash
cd frontend
npm install
npm run dev
```

Frontend runs at `http://localhost:5173` and calls backend at `http://localhost:5000` by default.

Use `VITE_API_BASE_URL` if backend URL differs.

## Supabase minimal setup

Run this SQL in Supabase SQL Editor:

```sql
create table if not exists profiles (
  id uuid primary key,
  email text,
  full_name text,
  updated_at timestamptz default now()
);

create table if not exists conversations (
  id uuid primary key,
  user_id uuid not null,
  title text not null,
  topic text not null,
  created_at timestamptz not null,
  updated_at timestamptz not null
);

create table if not exists messages (
  id uuid primary key,
  user_id uuid not null,
  conversation_id uuid not null,
  role text not null,
  content text not null,
  source text not null,
  created_at timestamptz not null
);
```

MVP auth flow:
- Sign up / sign in from app header (email + password).
- Frontend sends `x-user-id` to backend.
- Backend stores/fetches conversations/messages by that user id in Supabase.

## Key endpoint examples

### 1) Create conversation

`POST /api/conversations`

Request:
```json
{
  "title": "Python Basics Session",
  "topic": "Python functions",
  "site_url": "https://docs.python.org/3/tutorial/controlflow.html"
}
```

Notes:
- `title + topic` are required in normal mode.
- If `site_url` is provided and title/topic are missing, backend will infer suitable title/topic from the webpage.

### 1b) Infer title/topic from URL (preview before create)

`POST /api/conversations/infer`

Request:
```json
{
  "site_url": "https://docs.python.org/3/tutorial/controlflow.html"
}
```

Response:
```json
{
  "site_url": "https://docs.python.org/3/tutorial/controlflow.html",
  "title": "Python Control Flow Tutorial",
  "topic": "Python control flow"
}
```

Response:
```json
{
  "id": "7ce2...",
  "title": "Python Basics Session",
  "topic": "Python functions",
  "created_at": "2026-03-01T10:00:00Z",
  "updated_at": "2026-03-01T10:00:00Z"
}
```

### 2) Send chat message

`POST /api/conversations/<id>/message`

Request:
```json
{
  "text": "Can you explain parameters vs arguments?",
  "source": "text"
}
```

Response (shape):
```json
{
  "topic_policy": {
    "decision": "ALLOW",
    "rationale": "Message shares topic keywords.",
    "suggestions": []
  },
  "user_message": { "id": "...", "role": "user", "source": "text", "content": "..." },
  "assistant_message": { "id": "...", "role": "assistant", "source": "text", "content": "..." },
  "videos": [],
  "audio": {
    "provider": "vapi|vapi-stub",
    "audio_url": null,
    "audio_base64": "...",
    "content_type": "audio/wav"
  },
  "memory": { "status": "ok|stub|error", "detail": "..." }
}
```

### 3) STT

`POST /api/stt` (`multipart/form-data`, field: `audio`)

Response:
```json
{
  "transcript": "Hello can you quiz me on Python functions",
  "provider": "speechmatics|speechmatics-stub",
  "confidence": null
}
```

### 3b) STT Realtime Token

`POST /api/stt/token`

Request:
```json
{ "ttl": 180 }
```

Response:
```json
{
  "provider": "speechmatics",
  "jwt": "<short-lived-rt-token>",
  "rt_url": "wss://eu2.rt.speechmatics.com/v2/en"
}
```

### 4) Videos

`GET /api/conversations/<id>/videos?query=youtube%20videos%20about%20python%20functions`

Response:
```json
{
  "topic_policy": { "decision": "ALLOW", "rationale": "...", "suggestions": [] },
  "videos": [
    {
      "title": "Python Functions Tutorial",
      "channel": "Some Channel",
      "url": "https://www.youtube.com/watch?v=...",
      "duration": "12:33"
    }
  ]
}
```

### 5) Video summarize

`POST /api/conversations/<id>/videos/summarize`

Request:
```json
{
  "video_url": "https://www.youtube.com/watch?v=abc123",
  "transcript": "optional transcript text for real summary"
}
```

### 6) Scrape summarize (allowlist enforced)

`POST /api/conversations/<id>/scrape/summarize`

Request:
```json
{
  "url": "https://docs.python.org/3/tutorial/controlflow.html"
}
```

### 7) Quiz generate

`POST /api/conversations/<id>/quiz/generate`

Request:
```json
{ "level": 2 }
```

### 8) Quiz grade

`POST /api/conversations/<id>/quiz/grade`

Request:
```json
{
  "level": 2,
  "questions": [{ "id": 1, "question": "..." }],
  "answers": ["my answer"]
}
```

## Tool routing strategy (implemented in backend)

- Topic lock policy runs first on every user message.
- If decision is `REFUSE`: return refusal + on-topic suggestions.
- If `REDIRECT`: return gentle nudge + 2-3 on-topic prompts.
- If `ALLOW`:
  - Notion export intent (`export conversation to notion` / `summarize to notion`) => summarize full thread and upsert overwrite by topic in Notion.
  - Video intent (`show me videos`, `youtube`) => SerpAPI YouTube search tool.
  - Scrape endpoint => allowlist scrape + summarize tool.
  - Quiz endpoints => quiz generation/grade tool.
  - Otherwise => normal tutoring response (LLM if available, fallback template).

## Stub/placeholder notes (important)

- Speechmatics:
  - `POST /api/stt/token` creates a short-lived realtime JWT for browser streaming.
  - Frontend uses Speechmatics realtime session with `end_of_utterance_silence_trigger`, so transcription finalizes when user stops speaking.
  - `POST /api/stt` (batch) remains available as a fallback/testing path.
  - Conversation topic/title terms are sent as dynamic `additional_vocab` hints.
- Vapi:
  - `POST /api/tts` and chat responses use a placeholder payload.
  - Update request body to match your Vapi assistant/voice configuration.
- Video transcript fetch:
  - MVP supports transcript input in request body.
  - If transcript is missing, backend returns clear placeholder summary.
- backboard.io:
  - Upsert/fetch layer implemented with configurable base URL and local cache fallback.
  - Adjust endpoint paths if your backboard workspace uses different routes.
