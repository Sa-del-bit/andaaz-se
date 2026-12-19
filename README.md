# Andaaz Se — Traditional Recipe Preservation Platform

**Amazon Winter Hacks Hackathon Project**

*Andaaz Se* (literally "by feel / intuition") preserves family cooking knowledge by transforming cooking videos and voice recordings into structured, beginner-friendly recipes—capturing spoken instructions, visual cooking cues, hand-gesture ingredient estimates, and follow-up clarifications without inventing missing quantities.

---

## Architecture Overview

```text
React + TypeScript + Vite Frontend
            │  (HTTPS / REST — no AWS credentials in browser)
            ▼
      FastAPI Backend
       ├── Amazon S3 (original media + extracted key frames + audio notes)
       ├── Amazon Transcribe (timestamped speech-to-text)
       ├── Frame Extractor (OpenCV / optional ffmpeg key-frame selection)
       ├── Amazon Bedrock Multimodal (gesture estimation & readiness cues)
       ├── Strands Agents Orchestrator (extraction, fusion & validation)
       └── SQLAlchemy DB (SQLite locally → PostgreSQL-compatible)
```

See [docs/architecture.md](docs/architecture.md) for the full pipeline flow, Strands Agents design, planned database schema, and API contract.

---

## Folder Structure

```text
andaaz-se/
├── backend/
│   ├── app/
│   │   ├── api/routes/       # FastAPI routers (health now; sessions, media, recipes next)
│   │   ├── agents/           # Strands Agents orchestration & tools (Phase 5)
│   │   ├── core/             # Environment config & SQLAlchemy DB engine
│   │   ├── models/           # SQLAlchemy ORM models (SQLite / PostgreSQL compatible)
│   │   ├── pipeline/         # Frame extraction, gesture estimator, readiness detector
│   │   ├── schemas/          # Pydantic request/response contracts
│   │   ├── services/         # Real AWS integrations (S3, Transcribe, Bedrock)
│   │   └── main.py           # FastAPI application entrypoint
│   ├── .env.example          # Backend environment variable template
│   └── requirements.txt      # Python dependencies
├── frontend/
│   ├── src/
│   │   ├── components/       # Reusable UI components
│   │   ├── hooks/            # Custom React hooks (recording, polling, etc.)
│   │   ├── pages/            # Route-level views
│   │   ├── services/         # Typed FastAPI client (no AWS secrets)
│   │   ├── types/            # Shared TypeScript domain interfaces
│   │   ├── App.tsx           # Application foundation shell
│   │   ├── index.css         # Tailwind CSS entry
│   │   └── main.tsx          # React entrypoint
│   ├── .env.example          # Frontend environment variable template
│   ├── index.html
│   ├── package.json
│   ├── tsconfig.json
│   ├── tsconfig.node.json
│   └── vite.config.ts
├── docs/
│   └── architecture.md       # System design, Strands Agents flow, API & DB plan
├── .gitignore
└── README.md
```

---

## Prerequisites

- **Node.js**: 20+ (detected locally: v22.15.0, npm 10.9.2)
- **Python**: 3.11–3.13 recommended for widest prebuilt wheel support (detected locally: Python 3.14.3; verify binary wheels for `opencv-python-headless` during backend install)
- **Optional**: `ffmpeg` on PATH (for reliable handling of WebM/MOV recordings during frame extraction and audio extraction)
- **AWS Account & CLI** (for upcoming AWS integration phases):
  - An S3 bucket for raw media and extracted frames
  - IAM credentials with least-privilege access to S3, Transcribe, and Bedrock
  - Model access enabled in Amazon Bedrock for a multimodal model (e.g., Amazon Nova Pro or Anthropic Claude Sonnet)

---

## Environment Configuration

### Backend (`backend/.env`)

Copy the example file and fill in your values locally (never commit `.env`):

```powershell
Copy-Item backend\.env.example backend\.env
```

All AWS credentials, region, S3 bucket, Transcribe language options, and Bedrock model IDs live exclusively in `backend/.env` (or standard AWS IAM roles / credential chains in deployment).

### Frontend (`frontend/.env`)

```powershell
Copy-Item frontend\.env.example frontend\.env
```

The frontend only receives `VITE_API_BASE_URL`. **Never place AWS keys, bucket policies, or Bedrock configuration in frontend code or `VITE_*` variables.**

---

## Running Locally (Foundation Stage)

### 1. Backend

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Health endpoints:
- `GET http://localhost:8000/api/health`
- `GET http://localhost:8000/api/health/config` (boolean readiness flags only; never exposes secrets)

### 2. Frontend

```powershell
cd frontend
npm install
npm run dev
```

Open the Vite dev server URL shown in the terminal (default `http://localhost:5173`).

---

## Development Plan

| Phase | Scope | Status |
|-------|-------|--------|
| 0. Foundation | Repo structure, FastAPI & React skeletons, env templates, DB setup, architecture docs | **Complete** |
| 1. Data Model & Sessions | SQLAlchemy models (Session, MediaAsset, Transcript, Observation, Clarification, Recipe), CRUD APIs, Alembic | Planned |
| 2. Media Upload & S3 | Real S3 upload service, browser audio/video recording + file upload UI, playback URLs | Planned |
| 3. Transcribe & Audio Notes | Amazon Transcribe integration for primary video/audio and supplementary audio notes, timestamped transcript UI | Planned |
| 4. Visual Analysis Pipeline | Key-frame extraction, Gesture-to-Measurement Estimator, Cooking Readiness Detector via Amazon Bedrock | Planned |
| 5. Strands Agents Orchestration | Multi-step Strands recipe agent combining transcript, visual cues, text & audio notes; confidence & gap validation | Planned |
| 6. Clarification Loop | UI & API for user confirmation of missing quantities / ambiguous instructions (no invented values) | Planned |
| 7. Recipe Generation & Library | Beginner-friendly final recipe generation (timestamps, cues, quantities), saved recipe library & detail view | Planned |
| 8. Hackathon Polish | Demo flow walkthrough, error handling, retry controls, end-to-end verification | Planned |

---

## Security & Design Principles

- **No fake AWS integrations**: All S3, Transcribe, and Bedrock integrations will call real AWS SDKs (`boto3` / `strands-agents`) and surface clear configuration errors when credentials are missing.
- **No hallucinated quantities**: Ambiguous measurements or skipped steps are flagged for explicit user confirmation before finalizing a recipe.
- **Database portability**: Uses SQLAlchemy 2.0 ORM with `DATABASE_URL` defaulting to SQLite and cleanly switchable to PostgreSQL.
