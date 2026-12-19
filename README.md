# Andaaz Se — Traditional Recipe Preservation Platform

**Amazon Winter Hacks Hackathon Project**

*Andaaz Se* (literally "by feel / intuition") preserves family cooking knowledge by converting cooking videos and voice recordings into structured, beginner-friendly recipes—preserving spoken instructions, visual cooking cues, hand-gesture ingredient estimates, approximate phrases (like *"thoda sa"* and *"andaaz se"*), conflicting accounts, and follow-up clarifications without inventing missing quantities.

---

## Current Status & Capabilities (Phases 0–6C Implemented)

All backend and frontend layers through Phase 6C are implemented and verified with **offline automated tests** (`pytest` with mocked AWS/Strands clients, TypeScript check, and Vite production build). **Live AWS services (Amazon S3, Amazon Transcribe, Amazon Bedrock, and Strands-on-Bedrock) have not yet been tested against a live AWS account in this workspace.**

| Phase | Scope | Status |
|-------|-------|--------|
| 0. Foundation | FastAPI + React/TS/Vite/Tailwind v4 skeleton, env templates, SQLAlchemy & Alembic setup | **Complete** |
| 1. Data Model & Sessions | SQLAlchemy 2.0 ORM models, migrations, session CRUD & note endpoints | **Complete** |
| 2. Media Upload & Storage | Local dev storage + real `boto3` S3 presigned URLs, drag-and-drop upload, `MediaRecorder` UI | **Complete** |
| 3. Transcribe & Audio Notes | Async Amazon Transcribe jobs, verbatim timestamped segments, source-aware typed & audio notes | **Complete** |
| 4. Video Intelligence | OpenCV frame extraction, timestamp provenance, Bedrock Converse gesture & readiness analysis | **Complete** |
| 5A. Strands Schema & Config | `strands-agents` SDK integration, `RecipeSynthesisJob`, extended `Recipe`/`ClarificationItem`, migration `0004` | **Complete** |
| 5B. Agent & Zero-Trust Validator | Single Strands coordinator agent, strict Pydantic schemas, deterministic grounding validator | **Complete** |
| 5C. Synthesis API & Recipe Workspace | Migration `0005` (`servings_text`), coordinator, FastAPI routes, `RecipePanel`/`RecipeView`/`ClarificationList` | **Complete** |
| 6B. Session Isolation & Consistency | React session keys, stale-response guards, `full_analysis` observation selection, optional transcription `?session_id=` | **Complete** |
| 6C. Demo Polish & Docs | Delete Session UI, honest AWS/AI readiness indicators, full provenance summary, object-URL cleanup, warning fixes, updated docs | **Complete** |

---

## Architecture Overview

```text
React 19 + TypeScript + Vite Frontend
            │  (REST / presigned PUT & GET — no AWS credentials in browser)
            ▼
      FastAPI Backend (Python 3.14 / SQLAlchemy 2.0)
       ├── Storage: Local Dev Disk  OR  Private Amazon S3 (explicit, no silent fallback)
       ├── Speech-to-Text: Amazon Transcribe (async S3 jobs, en-IN / hi-IN / en-US / auto)
       ├── Frame Extraction: OpenCV (local or S3-backed videos, timestamp provenance)
       ├── Visual Analysis: Amazon Bedrock Converse multimodal (gesture & readiness cues)
       ├── Recipe Synthesis: Strands Agents (1 coordinator) + Zero-Trust Python Validator
       └── Database: SQLite locally (PostgreSQL-compatible via DATABASE_URL)
```

See [docs/architecture.md](docs/architecture.md) for the full technical design, database schema, state machines, and concurrency protections.

---

## What Works Without AWS vs. What Requires AWS

| Feature | Without AWS (`STORAGE_MODE=local`) | With AWS (`STORAGE_MODE=s3` + Bedrock) |
|---------|------------------------------------|-----------------------------------------|
| Session create, switch, delete (with active-job `409` guards) | **Works locally** | Works |
| Upload MP3/WAV/M4A/MP4/WebM & browser `MediaRecorder` capture | **Works locally** (labeled Local Dev Storage) | Uploads to private S3 via presigned PUT |
| Media playback & deletion | **Works locally** | Private presigned S3 GET |
| Typed notes & recorded audio notes (with playback) | **Works locally** | Works + optional Transcribe |
| Amazon Transcribe (original & audio-note transcription) | Disabled honestly (`400`/`503`, **no fake transcripts**) | **Requires S3 + AWS creds + IAM** |
| Video frame extraction (`frames_only`) | **Works locally** (OpenCV) | Works with S3-backed video & frames |
| Gesture & readiness visual analysis (`full_analysis`) | Disabled honestly (`503`, **no fake observations**) | **Requires `BEDROCK_MODEL_ID` + AWS creds + IAM** |
| Strands recipe synthesis | Disabled honestly (`503`) | **Requires `BEDROCK_MODEL_ID` + AWS creds + IAM** |
| Viewing existing recipes, versions, clarifications & finalizing | **Works locally** | Works |

---

## Folder Structure

```text
andaaz-se/
├── backend/
│   ├── alembic/versions/      # Migrations 0001 through 0005_phase5c_recipe_servings
│   ├── app/
│   │   ├── agents/            # Strands recipe agent, prompts, deterministic evidence loader & validator
│   │   ├── api/routes/        # health, sessions, media, notes, transcriptions, video_analysis, recipe_synthesis
│   │   ├── core/              # Settings (config.py) & SQLAlchemy DB engine (database.py)
│   │   ├── models/            # SQLAlchemy 2.0 ORM models (SQLite & PostgreSQL portable)
│   │   ├── pipeline/          # frame_extractor, aligner, gesture_estimator, readiness_detector, video & recipe coordinators
│   │   ├── repositories/      # session, media, note, transcription, video, recipe repositories
│   │   ├── schemas/           # Strict Pydantic v2 request/response & recipe schemas
│   │   ├── services/          # local_storage, s3_service, transcribe_service, bedrock_service
│   │   └── main.py            # FastAPI entrypoint & startup stale-job recovery
│   ├── tests/                 # 70 offline pytest tests (mocked AWS/Strands)
│   ├── .env.example
│   ├── alembic.ini
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── components/        # SessionSelector, SourceProvenanceSummary, Media*, TranscriptPanel, NotesPanel, VideoAnalysisPanel, FrameGallery, ObservationList, RecipePanel, RecipeView, ClarificationList
│   │   ├── hooks/             # useMediaRecorder.ts
│   │   ├── services/          # Typed FastAPI client (api.ts)
│   │   ├── types/             # Shared TypeScript interfaces
│   │   ├── utils/             # Media/timestamp helpers
│   │   └── App.tsx
│   ├── .env.example
│   └── package.json
└── docs/
    └── architecture.md
```

---

## Prerequisites

- **Python:** 3.11–3.13 recommended (verified locally on **Python 3.14.3** in `backend/.venv`)
- **Node.js:** 20+ (verified locally on **Node v22.15.0**, npm **10.9.2**)
- **Optional:** `ffmpeg` on `PATH` (recommended for reliable timestamps on browser-recorded WebM/MOV videos; not currently installed locally)
- **Optional (for live AWS features):** AWS account with private S3 bucket, CORS, IAM permissions, and Bedrock multimodal model access in `AWS_REGION`

---

## Local Launch Commands (Windows PowerShell)

### 1. Backend (port `8000`)

```powershell
cd C:\Users\Sanjana-G\.gemini\antigravity\scratch\andaaz-se\backend
# First-time setup (if .venv does not exist):
# python -m venv .venv
# .\.venv\Scripts\pip.exe install -r requirements.txt
# Copy-Item .env.example .env

.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
```

Health endpoints:
- `GET http://localhost:8000/api/health`
- `GET http://localhost:8000/api/health/config` (readiness flags only; never exposes secrets)

### 2. Frontend (port `5173`)

```powershell
cd C:\Users\Sanjana-G\.gemini\antigravity\scratch\andaaz-se\frontend
# First-time setup (if node_modules does not exist):
# npm install
# Copy-Item .env.example .env

npm run dev
```

Default CORS allows `http://localhost:5173` and `http://127.0.0.1:5173`. `frontend/.env` only takes `VITE_API_BASE_URL`—never place AWS secrets in frontend code or `VITE_*` variables.

### 3. Local Verification Commands

```powershell
# Backend tests (from backend/)
.\.venv\Scripts\pytest.exe -v
.\.venv\Scripts\alembic.exe check
.\.venv\Scripts\pip.exe check

# Frontend checks (from frontend/)
npm run lint
npm run build
```

---

## AWS Setup (Required Only for Live AWS Mode)

Copy `backend/.env.example` to `backend/.env` and configure:

```env
# Credentials (prefer IAM role or AWS_PROFILE; keep keys backend-only)
AWS_REGION=us-west-2
AWS_PROFILE=
AWS_ACCESS_KEY_ID=
AWS_SECRET_ACCESS_KEY=
AWS_SESSION_TOKEN=

# Private S3 storage (explicit — never silently falls back to local)
STORAGE_MODE=s3
S3_BUCKET_NAME=your-private-bucket-name
S3_PREFIX=andaaz-se
S3_PRESIGN_EXPIRES_SEC=900

# Amazon Transcribe
TRANSCRIBE_LANGUAGE_CODE=en-IN
TRANSCRIBE_IDENTIFY_LANGUAGE=false
TRANSCRIBE_LANGUAGE_OPTIONS=en-IN,hi-IN,en-US
TRANSCRIBE_SHOW_SPEAKER_LABELS=true
TRANSCRIBE_MAX_SPEAKERS=4
TRANSCRIBE_OUTPUT_PREFIX=andaaz-se/transcripts

# Amazon Bedrock & Strands Recipe Synthesis (reuses BEDROCK_MODEL_ID & AWS_REGION)
BEDROCK_MODEL_ID=your-enabled-converse-multimodal-model-id
BEDROCK_MAX_TOKENS=1500
BEDROCK_MAX_RETRIES=2
SYNTHESIS_MAX_TOKENS=3000
SYNTHESIS_ALLOW_PARTIAL_SOURCES=true
```

**Minimum S3 CORS configuration** (private bucket, *Block all public access* enabled):
```json
[
  {
    "AllowedHeaders": ["Content-Type"],
    "AllowedMethods": ["GET", "PUT", "HEAD"],
    "AllowedOrigins": ["http://localhost:5173"],
    "ExposeHeaders": ["ETag"],
    "MaxAgeSeconds": 3000
  }
]
```

**Required least-privilege IAM permissions:**
- **S3:** `s3:PutObject`, `s3:GetObject`, `s3:DeleteObject`, `s3:ListBucket` (scoped to bucket/prefix)
- **Transcribe:** `transcribe:StartTranscriptionJob`, `transcribe:GetTranscriptionJob`
- **Bedrock:** `bedrock:InvokeModel` (scoped to your enabled model / cross-region inference profile ARN)

> **PostgreSQL portability:** Set `DATABASE_URL=postgresql+psycopg://user:password@host:5432/andaaz_se` and uncomment `psycopg[binary]` in `backend/requirements.txt`, then run `alembic upgrade head`.

---

## Implemented API Summary

- **Health:** `GET /api/health`, `GET /api/health/config`
- **Sessions & Notes:** `POST/GET /api/sessions`, `GET/PATCH/DELETE /api/sessions/{session_id}`, `POST/GET /api/sessions/{session_id}/notes`, `POST /api/sessions/{session_id}/notes/audio`, `GET/DELETE /api/sessions/{session_id}/notes/{note_id}`, `GET /api/sessions/{session_id}/sources`
- **Media:** `POST /api/sessions/{session_id}/media/initiate`, `PUT /api/media/{media_id}/local-upload`, `POST /api/sessions/{session_id}/media/{media_id}/complete`, `GET /api/sessions/{session_id}/media`, `GET/DELETE /api/media/{media_id}`, `GET /api/media/{media_id}/download-url`, `GET /api/media/{media_id}/local-content`
- **Transcriptions:** `POST /api/sessions/{session_id}/media/{media_id}/transcribe`, `GET /api/sessions/{session_id}/transcriptions`, `GET /api/transcriptions/{job_id}` (optional `?session_id=`), `POST /api/transcriptions/{job_id}/refresh` (optional `?session_id=`), `GET /api/sessions/{session_id}/transcripts`
- **Video Intelligence:** `POST /api/sessions/{session_id}/media/{media_id}/analyze`, `GET /api/sessions/{session_id}/analysis-jobs`, `GET /api/analysis-jobs/{job_id}`, `GET /api/sessions/{session_id}/frames`, `GET /api/frames/{frame_id}/url`, `GET /api/frames/{frame_id}/local-content`, `GET /api/sessions/{session_id}/observations`, `GET /api/sessions/{session_id}/estimates`, `GET /api/observations/{observation_id}/evidence`
- **Recipe Synthesis & Clarifications:** `POST /api/sessions/{session_id}/recipes/synthesize`, `GET /api/sessions/{session_id}/synthesis-jobs`, `GET /api/synthesis-jobs/{job_id}`, `GET /api/sessions/{session_id}/recipes`, `GET /api/sessions/{session_id}/recipes/latest`, `GET /api/sessions/{session_id}/recipes/{recipe_id}`, `POST /api/sessions/{session_id}/recipes/{recipe_id}/finalize`, `GET /api/sessions/{session_id}/clarifications` (optional `?status=`), `PATCH /api/sessions/{session_id}/clarifications/{clarification_id}`

---

## Known Limitations

- **In-process background jobs:** Video analysis and recipe synthesis run via FastAPI `BackgroundTasks`. They are **not durable across backend restarts**; startup hooks mark stranded active jobs `failed` so users can retry safely.
- **Live AWS verification pending:** All AWS S3, Transcribe, Bedrock, and Strands integrations use real SDKs and are covered by mocked offline tests; end-to-end live AWS testing requires user-supplied `backend/.env` credentials and enabled Bedrock model access.
- **No authentication / multi-tenant isolation:** Designed for single-user local hackathon demonstrations (session ownership query parameters guard accidental cross-session access).
- **No automated frontend test runner:** Frontend is verified via `tsc --noEmit` and Vite production build; Vitest/Playwright are not installed.
- **Cross-language ingredient validation:** Strict deterministic validation may conservatively reject exact quantities when English source text (e.g., *"carrots"*) is paired with a Hindi-only ingredient name (e.g., *"Gajar"*); bilingual names (e.g., *"Gajar (Carrots)"*) resolve this.
- **Optional `ffmpeg`:** Without `ffmpeg`, browser-recorded WebM videos may report FPS-derived estimated timestamps (`~MM:SS (estimated)`).
- **`ix_recipes_session_version`:** Non-unique index; version uniqueness relies on the active-job guard plus `SELECT ... FOR UPDATE` row locking on PostgreSQL (serialized transactions on SQLite).

---

## Grounding & Security Principles

- **Zero fake AWS integrations:** Unconfigured AWS services return explicit `400`/`503` notices—never fabricated transcripts, observations, or recipes.
- **Source provenance preserved:** Original transcripts, audio-note transcripts, audio notes, typed notes, visual observations, and clarifications are stored and displayed separately.
- **Conservative uncertainty:** Qualitative phrases (*"thoda sa"*, *"andaaz se"*), estimated video timestamps, conflicting statements, and `kept_approx` answers remain visibly marked even after finalization.
- **Dismissed clarifications stay historical:** Never reused as accepted recipe evidence.
