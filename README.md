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

## Phase 2: Media Upload, Browser Recording & Storage

Andaaz Se supports uploading existing audio/video files (`MP3`, `WAV`, `M4A`, `MP4`, `WebM`) and recording audio or video+audio directly in the browser using the `MediaRecorder` API.

### Storage Modes (Explicit — No Silent Fallback)

1. **Local Development Mode (`STORAGE_MODE=local`, default)**
   - Works without AWS credentials for local development and testing.
   - Stores files safely on disk under `LOCAL_STORAGE_DIR` (default `./data/uploads`) with path-traversal protection and max-size enforcement.
   - Every asset explicitly records `storage_type: "local"` and is badged **Local Dev Storage** in the UI—never disguised as Amazon S3.

2. **Amazon S3 Mode (`STORAGE_MODE=s3`)**
   - Uses a private S3 bucket and `boto3` short-lived presigned URLs (`put_object` for browser-to-S3 uploads, `get_object` for playback).
   - Verifies every upload with `head_object` before marking `upload_status: "uploaded"`.
   - Never uses public buckets, public ACLs, or frontend AWS credentials.
   - If `S3_BUCKET_NAME` or AWS credentials are missing, the backend returns a clear `503` configuration error instead of falling back silently.

### AWS S3 Setup Checklist

1. Create a **private** S3 bucket (keep *Block all public access* enabled).
2. Configure **CORS** on the bucket so the browser can upload via presigned `PUT` URLs:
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
3. Attach least-privilege IAM permissions (`s3:PutObject`, `s3:GetObject`, `s3:DeleteObject`, `s3:ListBucket` scoped to your bucket/prefix).
4. Set in `backend/.env`:
   ```env
   STORAGE_MODE=s3
   AWS_REGION=us-west-2
   S3_BUCKET_NAME=your-private-bucket-name
   S3_PREFIX=andaaz-se
   S3_PRESIGN_EXPIRES_SEC=900
   # Prefer AWS_PROFILE or IAM role; or set AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY locally
   ```

### Media API Endpoints

| Method | Endpoint | Purpose |
|--------|----------|---------|
| `POST` | `/api/sessions/{session_id}/media/initiate` | Validate type/size & return upload target (S3 presigned PUT or local PUT) |
| `PUT` | `/api/media/{media_id}/local-upload` | Direct byte upload endpoint (local mode only) |
| `POST` | `/api/sessions/{session_id}/media/{media_id}/complete` | Verify stored object exists & size matches before marking `uploaded` |
| `GET` | `/api/sessions/{session_id}/media` | List media assets for a session |
| `GET` | `/api/media/{media_id}` | Retrieve media metadata |
| `GET` | `/api/media/{media_id}/download-url` | Return private presigned S3 GET URL or local stream URL |
| `GET` | `/api/media/{media_id}/local-content` | Stream stored local media (local mode only) |
| `DELETE` | `/api/media/{media_id}` | Delete underlying object from storage and remove DB record |

---

## Phase 3: Amazon Transcribe, Audio Notes & Source Provenance

Andaaz Se preserves every piece of cooking knowledge with clear source provenance—never merging original recordings and user notes into one indistinguishable transcript.

### Source Categories (Strictly Separated)

- **`original_media` / `transcribe`**: Verbatim timestamped segments from the original family cooking audio/video via Amazon Transcribe.
- **`user_audio_note` (`audio_note`)**: Follow-up voice notes recorded via the browser `MediaRecorder`, stored separately with original audio preserved and separately transcribed.
- **`user_typed`**: Typed clarifications, tips, ingredient details, or corrections with category tags (`ingredient`, `tip`, `correction`, `observation`, `general`).
- **`visual_observations`**: Reserved for Phase 4 Gesture-to-Measurement and Cooking Readiness cues.

When two sources disagree (e.g., original transcript says *"two spoons of ghee"* while a user note says *"three spoons"*), **both are preserved separately** via `GET /api/sessions/{session_id}/sources` for later clarification.

### Amazon Transcribe Configuration & IAM Permissions

1. Run with `STORAGE_MODE=s3` and a private `S3_BUCKET_NAME`.
2. Configure backend env vars in `backend/.env`:
   ```env
   TRANSCRIBE_LANGUAGE_CODE=en-IN
   TRANSCRIBE_IDENTIFY_LANGUAGE=false
   TRANSCRIBE_LANGUAGE_OPTIONS=en-IN,hi-IN,en-US
   TRANSCRIBE_SHOW_SPEAKER_LABELS=true
   TRANSCRIBE_MAX_SPEAKERS=4
   TRANSCRIBE_OUTPUT_PREFIX=andaaz-se/transcripts
   ```
3. Required least-privilege IAM permissions for Transcribe + private output bucket:
   - `transcribe:StartTranscriptionJob`
   - `transcribe:GetTranscriptionJob`
   - `s3:GetObject` (read uploaded media & completed transcript JSON)
   - `s3:PutObject` (allow Transcribe output to be saved under `TRANSCRIBE_OUTPUT_PREFIX`)

> **Local Development Mode:** Amazon Transcribe requires media stored in S3. In `STORAGE_MODE=local`, the app **never fabricates fake transcripts**—it displays an explicit notice explaining that AWS Transcribe is unavailable while still allowing typed notes, recorded audio notes, and local audio playback.

### Phase 3 API Endpoints

| Method | Endpoint | Purpose |
|--------|----------|---------|
| `POST` | `/api/sessions/{session_id}/media/{media_id}/transcribe` | Start async AWS Transcribe job (prevents duplicates with `409`) |
| `GET` | `/api/sessions/{session_id}/transcriptions` | List transcription jobs for a session |
| `GET` | `/api/transcriptions/{job_id}` | Retrieve job status metadata without starting a new job |
| `POST` | `/api/transcriptions/{job_id}/refresh` | Poll AWS Transcribe and persist verbatim segments when completed |
| `GET` | `/api/sessions/{session_id}/transcripts` | List ordered timestamped segments (filterable by `source`, `media_asset_id`, `transcription_job_id`) |
| `GET` | `/api/sessions/{session_id}/sources` | Source-aware view keeping all provenance categories separated |
| `POST` | `/api/sessions/{session_id}/notes/audio` | Create a user audio note linked to an uploaded `MediaAsset` (optional auto-transcribe) |
| `GET` | `/api/sessions/{session_id}/notes/{note_id}` | Retrieve a single user note |
| `DELETE` | `/api/sessions/{session_id}/notes/{note_id}` | Delete a user note without affecting original transcripts |

---

## Phase 4: Video Intelligence (Frames, Gesture Estimation & Readiness Detection)

Andaaz Se extracts capped, timestamp-tracked key frames from cooking videos and analyzes them with a configurable Amazon Bedrock multimodal model via the Converse API.

### Two Explicit Analysis Modes
- **`frames_only`**: Works locally (OpenCV) or with S3 — extracts JPEG frames, filters blur/duplicates, preserves timestamp provenance, and never invents visual observations.
- **`full_analysis`**: Runs frame extraction + **Gesture-to-Measurement Estimator** + **Cooking Readiness Detector** using `BEDROCK_MODEL_ID` (returns `503` if Bedrock model ID or AWS credentials are missing).

### Timestamp Provenance & Strict Grounding
- Every frame tracks `timestamp_source` (`decoder_reported` | `fps_derived_estimate` | `unavailable`) and `timestamp_is_estimated`. UI labels estimated timestamps explicitly (`~MM:SS (est.)`).
- Every `VisualObservation` has a **non-nullable `frame_id` (`RESTRICT` FK)** and database-enforced supporting frame links (`observation_evidence_frames`).
- Bedrock JSON output is zero-trust validated (`extra="forbid"`, strict `confidence` ∈ `[0.0, 1.0]` with no clamping, `evidence_modality: "visual"`, and job/session ID allow-lists). Taste, smell, and sound stay exclusively in transcripts/notes.
- Failed `force_restart` runs preserve the previous completed analysis; media deletion is blocked (`409`) while jobs are active and preserves DB rows with `cleanup_status="failed"` for retry if storage deletion fails.

### Additional AWS Config & IAM Permissions
```env
BEDROCK_MODEL_ID=your-enabled-converse-multimodal-model-id
BEDROCK_MAX_TOKENS=1500
BEDROCK_MAX_RETRIES=2
FRAME_SAMPLE_INTERVAL_SEC=3
MAX_FRAMES_PER_VIDEO=24
FRAME_MAX_DIMENSION=1024
FRAME_JPEG_QUALITY=82
FRAME_BLUR_THRESHOLD=60.0
FRAME_ALIGNMENT_WINDOW_SEC=4.0
FRAME_BATCH_SIZE=4
```
IAM permissions: `bedrock:InvokeModel` (scoped to chosen model/inference profile ARN) plus `s3:GetObject` / `s3:PutObject` / `s3:DeleteObject` for videos and private extracted frames.

> **Background Jobs Caveat:** Phase 4 uses FastAPI `BackgroundTasks` with a worker-independent coordinator (`video_coordinator.py`). In-process jobs do not survive backend restarts; on startup, any stranded active jobs are cleanly transitioned to `failed` so they can be retried.

### Phase 4 API Endpoints

| Method | Endpoint | Purpose |
|--------|----------|---------|
| `POST` | `/api/sessions/{session_id}/media/{media_id}/analyze` | Queue `frames_only` or `full_analysis` job (`202`; `409` duplicate/active guard) |
| `GET` | `/api/sessions/{session_id}/analysis-jobs` | List analysis jobs for a session |
| `GET` | `/api/analysis-jobs/{job_id}` | Check job status, counts, and error details |
| `GET` | `/api/sessions/{session_id}/frames` | List extracted frames (latest completed job per video by default) |
| `GET` | `/api/frames/{frame_id}/url` | Private presigned S3 GET URL or local frame stream URL |
| `GET` | `/api/frames/{frame_id}/local-content` | Stream local extracted JPEG frame (local mode only) |
| `GET` | `/api/sessions/{session_id}/observations` | List visual observations (supports `?category=` / `?observation_type=`) |
| `GET` | `/api/sessions/{session_id}/estimates` | List gesture-to-measurement estimates |
| `GET` | `/api/observations/{observation_id}/evidence` | Observation + primary/supporting frames + aligned transcript segment |

---

## Development Plan

| Phase | Scope | Status |
|-------|-------|--------|
| 0. Foundation | Repo structure, FastAPI & React skeletons, env templates, DB setup, architecture docs | **Complete** |
| 1. Data Model & Sessions | SQLAlchemy models, Alembic migrations, session CRUD APIs | **Complete** |
| 2. Media Upload & S3 | Storage abstraction (local dev + real `boto3` S3 presigned URLs), upload & MediaRecorder UI, tests | **Complete** |
| 3. Transcribe & Audio Notes | Async Amazon Transcribe jobs, verbatim timestamped segments, audio/typed notes, source provenance | **Complete** |
| 4. Video Intelligence | OpenCV frame extraction, timestamp provenance, Bedrock Converse gesture/readiness pipeline, strict validation, tests | **Complete** |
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
