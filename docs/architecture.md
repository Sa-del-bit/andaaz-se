# Andaaz Se — Architecture & Technical Design (Phases 0–6C)

## 1. System Architecture

```mermaid
flowchart LR
    UI["React 19 + TS + Vite Frontend"] -->|"REST / Presigned PUT & GET"| API["FastAPI Backend"]
    API --> ST["Local Dev Disk OR Private Amazon S3"]
    API --> DB["SQLAlchemy 2.0 DB (SQLite -> PostgreSQL)"]
    API --> TR["Amazon Transcribe (Async STT)"]
    API --> FE["OpenCV Frame Extractor"]
    FE --> ST
    FE --> BR["Amazon Bedrock Converse Multimodal"]
    BR -->|"Gesture & Readiness Observations"| SA["Strands Recipe Agent (1 Coordinator)"]
    TR -->|"Timestamped Transcripts"| SA
    UI -->|"Typed & Audio Notes"| API
    API -->|"Source-Separated Context"| SA
    SA -->|"Zero-Trust Python Validator"| DB
    DB -->|"Recipes & Clarifications"| UI
```

### Separation of Responsibilities
- **Frontend (`frontend/`):** Media upload/recording, session switching with strict key/ref isolation, transcription refresh, note creation/playback, video frame & observation evidence inspection, recipe synthesis workspace, version browser, clarification review, and finalization. Holds **zero AWS credentials**.
- **Backend (`backend/`):** Storage abstraction (`local` or `s3`), async Transcribe job orchestration, OpenCV frame extraction with timestamp provenance, Bedrock Converse multimodal analysis, single-coordinator Strands Agents recipe synthesis with zero-trust deterministic validation, atomic versioned persistence, startup recovery, and SQLAlchemy 2.0 persistence.

---

## 2. Implemented Pipeline Workflows

### A. Media Capture & Storage (Phase 2)
1. `POST /api/sessions/{id}/media/initiate` validates MIME (`MP3`, `WAV`, `M4A`, `MP4`, `WebM`) and `MAX_UPLOAD_SIZE_MB` (returns `413` `HTTP_413_CONTENT_TOO_LARGE` when exceeded), records `MediaAsset(upload_status="pending")`, and returns either a private S3 presigned `PUT` target or `/api/media/{id}/local-upload`.
2. Browser uploads bytes directly with XHR progress events.
3. `POST /api/sessions/{id}/media/{id}/complete` verifies object existence and byte size (`head_object` on S3, file stat locally) before marking `upload_status="uploaded"`.
4. Playback uses `GET /api/media/{id}/download-url` (short-lived presigned GET URL or local stream).

### B. Amazon Transcribe & Source-Aware Notes (Phase 3 + 6B)
- `POST /api/sessions/{id}/media/{id}/transcribe` rejects local-only assets (`400`) and missing S3/creds (`503`), prevents duplicates (`409`), and starts an async `boto3` Transcribe job with `source_type` (`original_media` or `audio_note`).
- `GET /api/transcriptions/{job_id}` and `POST /api/transcriptions/{job_id}/refresh` accept optional `?session_id=` (returning `404` on mismatch without calling AWS).
- `GET /api/sessions/{id}/sources` returns `original_transcripts`, `audio_note_transcripts`, `audio_notes`, `typed_notes`, `visual_observations`, and `transcription_jobs` separately so conflicts are preserved rather than silently resolved.

### C. Video Intelligence (Phase 4 + 6B)
- `POST /api/sessions/{id}/media/{id}/analyze` queues `VideoAnalysisJob` (`frames_only` or `full_analysis`) via FastAPI `BackgroundTasks` (`202 Accepted`).
- Frame extraction uses sequential OpenCV `cap.grab()` + selective `cap.retrieve()`, priority-capped at `MAX_FRAMES_PER_VIDEO`, tracking `timestamp_source` (`decoder_reported` | `fps_derived_estimate` | `unavailable`).
- **Observation selection parity (Phase 6B):** `list_frames_for_session` selects the latest completed job (`nullslast()`), while observation/estimate queries (`video_repository.list_observations_for_session`, `session_repository.list_observations`) and Phase 5B's `load_session_evidence_bundle` use `latest_completed_full_analysis_job_ids_for_session` (`mode == "full_analysis"`, `nullslast()`, preserving legacy `analysis_job_id IS NULL`) so a newer `frames_only` run never hides full-analysis observations.
- Bedrock Converse output undergoes strict Pydantic validation (`extra="forbid"`, finite `[0.0, 1.0]` confidence with no clamping, `evidence_modality: "visual"`, and job/session ID allow-lists).
- FK integrity: `VisualObservation.frame_id` and `observation_evidence_frames.frame_id` use `RESTRICT`. Cleanup runs observations → frame storage → frame rows → job → original media object → media row; storage failures retain DB rows (`cleanup_status="failed"`) for retry.

### D. Strands Recipe Synthesis & Zero-Trust Validator (Phases 5A–5C)
- **Dependencies:** `strands-agents>=1.70.0,<2.0.0` (core SDK only; `strands-agents-tools` omitted in favor of custom `@tool` wrappers and deterministic Python helpers). Reuses `BEDROCK_MODEL_ID`, `AWS_REGION`, `BEDROCK_MAX_RETRIES`, and `SYNTHESIS_MAX_TOKENS` (no `STRANDS_MODEL_ID`).
- **Single coordinator (`backend/app/agents/recipe_agent.py`):** Loads evidence deterministically in Python (`load_session_evidence_bundle`), creates a Strands `Agent` (`tools=[]`, `callback_handler=None`, `temperature=0.0`, `streaming=False`) passing `boto_session` (without duplicate `region_name`) and explicit `BotocoreConfig` timeouts (`connect_timeout=10`, `read_timeout=90`). Runs **1 primary invocation + at most 1 repair invocation on a fresh `Agent`** (preventing duplicated evidence history).
- **Zero-trust validator (`backend/app/agents/tools.py`):**
  - Parses JSON with `parse_constant` rejecting `NaN`/`Infinity`.
  - Validates `RecipeSynthesisOutput` (`extra="forbid"`, non-empty recipe, `status` restricted to `draft | needs_clarification`, `draft` forbidden when uncertainties, proposed clarifications, uncertain/approx/estimated/unknown items, or `pending_clarification_count > 0` exist).
  - Enforces session ownership, exact `source_type` match, modality match, no duplicate `(source_type, source_id)`.
  - Validates `servings_text` against `servings_source_refs` (excluding generic `"for"` from serving inference; propagating units across hyphenated/`to` ranges).
  - Scans prose fields (`description`, `ingredients[].name`, `quantity_text`, `instruction`, `cue`, `duration_text`, `temperature_text`, `servings_text`) with unit/clause/entity-aware `NumericClaim` extraction (word-bounded splitting on `with`/`plus`/`:`, mixed/simple fractions, English/Hindi number words).
  - Blocks spoken sensory terms (smell/aroma/taste/sound in English & Hindi transliterations) on visual cues and rejects contradictory `cue_type`/`modality`.
  - Requires `timestamp_is_estimated=true` (rejects `false` and `null`) when citing estimated visual observations.
- **Orchestration (`backend/app/pipeline/recipe_coordinator.py`):**
  - State machine: `queued → running → completed` or `queued/running → failed` (terminal).
  - Dedicated DB session per worker; holds `SELECT ... FOR UPDATE` (on non-SQLite dialects) only during short persistence transactions—never across Bedrock inference.
  - Verifies job is still `running` and session still exists (`db.expire_all()`) before committing.
  - Atomically commits `MAX(version) + 1` `Recipe` (with `servings_text` & `servings_source_refs`), deduplicated `ClarificationItem`s (deduped across all 4 statuses using normalized `(category, field_reference)` or normalized `question`), job `completed`, and `Session.status`. Rolls back cleanly on failure and persists a sanitized error message in a separate transaction.
- **Clarification & finalization policy:**
  - `confirmed` (requires explicit non-empty `user_response`), `kept_approx` (accepted approximation, stays visibly marked approximate), `dismissed` (historical only—never accepted evidence), `pending` (unresolved—blocks finalization with `409`).
  - Finalization permits `kept_approx` items and documented uncertainties to remain visibly marked rather than fabricating certainty.

### E. Session Deletion & Startup Recovery
- `DELETE /api/sessions/{id}` returns `409 Conflict` if any `VideoAnalysisJob` **or** `RecipeSynthesisJob` is active, cleans stored frames/media first (preserving DB rows on failure for retry), and deletes DB rows in FK-safe order inside one atomic transaction.
- `lifespan` in `backend/app/main.py` invokes both `recover_stale_active_jobs(SessionLocal)` and `recover_stale_synthesis_jobs(SessionLocal)` inside `try/except` with logging and zero AWS calls.

---

## 3. Database Schema (Alembic Head: `0005_phase5c_recipe_servings`)

All tables use `String(36)` UUID primary keys, timezone-aware `UTCDateTime`, and portable SQLAlchemy `JSON` columns.

| Table | Key Purpose |
|-------|-------------|
| `sessions` | Top-level cooking session (`id`, `title`, `status`, timestamps) |
| `media_assets` | Original media & audio notes (`storage_type`, `s3_key`, `upload_status`, `file_size`) |
| `transcription_jobs` | Async Amazon Transcribe job tracking (`job_name`, `source_type`, `status`, `detected_language`) |
| `transcript_segments` | Verbatim timestamped speech segments (`start_time`, `end_time`, `speaker`, `source`) |
| `video_analysis_jobs` | Phase 4 extraction/analysis job state (`mode`, `status`, counts, timestamps) |
| `video_frames` | Extracted key frames (`timestamp`, `timestamp_source`, `timestamp_is_estimated`, `cleanup_status`) |
| `visual_observations` | Grounded visual cues (`frame_id` NOT NULL `RESTRICT`, `category`, `metadata_json`, `evidence_timestamp_source`) |
| `observation_evidence_frames` | Join table linking observations to supporting frames (`frame_id` `RESTRICT`) |
| `user_notes` | Typed notes & audio notes (`input_type`, `note_type`, `source`, `content`, `original_audio_s3_key`) |
| `recipe_synthesis_jobs` | Phase 5 synthesis job lifecycle (`status` CHECK, `model_id`, `input_snapshot_summary`, `error_message`) |
| `clarification_items` | 4-status clarification records (`synthesis_job_id` `SET NULL`, `category`, `field_reference`, `evidence_refs`, timestamps) |
| `recipes` | Versioned recipes (`synthesis_job_id` `SET NULL`, `status` CHECK, `version`, `servings_text`, `servings_source_refs`, JSON sections) |

Migrations: `0001_initial_schema` → `0002_phase3_transcription_notes` → `0003_phase4_video_intelligence` → `0004_phase5_recipe_synthesis` → `0005_phase5c_recipe_servings`.

---

## 4. Key Frontend Guarantees (Phases 5C–6C)

- Every session-scoped panel and sub-panel is keyed by `sessionId` (`MediaUploadZone`, `MediaRecorderPanel`, `MediaAssetList`, `TranscriptPanel`, `NotesPanel`, `VideoAnalysisPanel`, `FrameGallery`, `ObservationList`, `RecipePanel`), backed by `activeSessionIdRef`/`sessionLoadSeqRef`/`mountedRef` guards so async responses and recorded blobs cannot bleed across sessions.
- `useMediaRecorder` stops tracks, clears recorder event handlers, and deterministically revokes object URLs on replacement, reset, mode switch, and unmount.
- `SourceProvenanceSummary` shows all 5 evidence categories separately plus clarification status breakdown.
- Top status bar reflects actual `/api/health/config` flags truthfully (`Configured (unverified live)` vs. `Unavailable` / `Needs AWS creds` / `Unconfigured`).
- `ClarificationList` never silently confirms `suggested_value` when input is empty (`Use suggestion` is opt-in).
- `SessionSelector` provides confirmed session deletion with clear `409` active-job feedback and graceful last-session handling.

---

## 5. Key Risks & Limitations

- **Non-durable background tasks:** FastAPI `BackgroundTasks` run in-process and do not survive restarts (mitigated via startup recovery hooks).
- **Live AWS unverified:** Real S3, Transcribe, Bedrock, and Strands-on-Bedrock execution requires user-configured `backend/.env`, CORS, IAM, and enabled model access.
- **No frontend automated test suite:** Only `tsc --noEmit` and Vite build are configured; backend has 70 offline pytest tests.
- **Optional `ffmpeg`:** Without `ffmpeg`, WebM recordings may rely on FPS-derived estimated timestamps.
- **Single-user scope:** No authentication or multi-tenant isolation layer is included in this hackathon build.
- **Version uniqueness:** `ix_recipes_session_version` is non-unique; concurrency safety relies on the active-job guard plus `SELECT ... FOR UPDATE` row locking on PostgreSQL.
