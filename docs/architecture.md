# Andaaz Se — Architecture & Technical Plan

## 1. System Architecture

```mermaid
flowchart LR
    UI["React + TS + Vite Frontend"] -->|"REST / Multipart Upload"| API["FastAPI Backend"]
    API --> S3["Amazon S3 (Media, Frames, Notes)"]
    API --> DB["SQLAlchemy DB (SQLite → PostgreSQL)"]
    API --> TR["Amazon Transcribe (Timestamped STT)"]
    API --> FE["Video Frame Extractor (OpenCV / ffmpeg)"]
    FE --> S3
    FE --> BR["Amazon Bedrock Multimodal"]
    BR -->|"Gesture & Readiness Cues"| SA["Strands Agents Orchestrator"]
    TR -->|"Timestamped Transcript"| SA
    UI -->|"Text & Audio Notes"| API
    API -->|"Note Transcript / Text"| SA
    SA -->|"Uncertain Items"| UI
    UI -->|"User Confirmations"| API
    SA -->|"Final Verified Recipe"| DB
```

### Separation of Responsibilities
- **Frontend (`frontend/`)**: Media capture/upload, live processing status polling, supplementary text & audio note input, interactive clarification prompts, and beginner-friendly recipe browsing. Holds **no AWS credentials**.
- **Backend (`backend/`)**: Auth-ready API boundary, S3 storage orchestration, Transcribe job management, frame extraction, Bedrock multimodal inference, Strands Agents orchestration, and persistent storage via SQLAlchemy.

---

### Media Upload Workflow (Phase 2)

```text
Browser (Upload File or MediaRecorder Blob)
  1. POST /api/sessions/{id}/media/initiate
       → validates MIME (MP3/WAV/M4A/MP4/WebM) & MAX_UPLOAD_SIZE_MB
       → creates MediaAsset (upload_status="pending", storage_type="local"|"s3")
       → returns short-lived S3 presigned PUT URL OR local PUT endpoint
  2. PUT <upload_url>  (with XHR progress events)
       → S3 mode: browser uploads directly to private S3 bucket
       → Local mode: browser uploads to /api/media/{media_id}/local-upload
  3. POST /api/sessions/{id}/media/{media_id}/complete
       → S3 mode: verifies via head_object (existence + size)
       → Local mode: verifies file on disk (existence + size)
       → marks upload_status="uploaded" only after verification succeeds
```

Playback uses `GET /api/media/{media_id}/download-url`, returning a short-lived private presigned `GET` URL in S3 mode or `/api/media/{media_id}/local-content` in local mode. Deletion removes the underlying object via the asset's recorded `storage_type` provider before deleting the DB row.

---

### Transcription & Source Provenance (Phase 3)

```text
Uploaded S3 Media (original_media OR audio_note)
  1. POST /api/sessions/{id}/media/{media_id}/transcribe
       → rejects local-only assets (400) & missing AWS creds/bucket (503)
       → prevents duplicate active/completed jobs (409 unless force_restart=true)
       → calls real boto3 start_transcription_job with unique job name
       → stores output JSON in private S3 bucket under TRANSCRIBE_OUTPUT_PREFIX
  2. POST /api/transcriptions/{job_id}/refresh
       → polls real get_transcription_job
       → on COMPLETED: reads private S3 JSON, parses verbatim timestamped segments
       → stores segments under job.source_type ('original_media' | 'audio_note')
       → if source_type == 'audio_note': updates linked UserNote.content only
  3. GET /api/sessions/{id}/sources
       → returns original_transcripts, audio_note_transcripts, audio_notes,
         typed_notes, visual_observations, and transcription_jobs separately
```

Disagreements across sources are intentionally preserved side-by-side so later recipe-generation and clarification phases surface them instead of silently choosing one value.

---

### Video Intelligence Pipeline (Phase 4)

- **Execution**: `POST /api/sessions/{id}/media/{media_id}/analyze` persists `VideoAnalysisJob(status="queued")` and dispatches worker-independent `video_coordinator.run_analysis_job(...)` via FastAPI `BackgroundTasks` (returning `202 Accepted`). In-process jobs are not durable across restarts; startup `recover_stale_active_jobs()` transitions stranded active jobs to `failed`.
- **State machine**: `queued → extracting_frames → analyzing → completed` (or `extracting_frames → completed` for `frames_only`), with any non-terminal state allowed to transition to `failed`. Invalid transitions raise `InvalidJobTransitionError`.
- **Frame extraction**: Sequential OpenCV `cap.grab()` + selective `cap.retrieve()`, priority-capped at `MAX_FRAMES_PER_VIDEO` (transcript cues first), blur/histogram dedup filtering, resized JPEG (`FRAME_MAX_DIMENSION`), and explicit timestamp provenance (`decoder_reported`, `fps_derived_estimate`, `unavailable`).
- **FK integrity & deletion ordering**: `VisualObservation.frame_id` is non-nullable (`RESTRICT`), supporting frames use `observation_evidence_frames` (`frame_id` `RESTRICT`), and explicit cleanup order is: observations → frame storage objects → frame rows → job → original media object → media row. Active jobs block `DELETE /api/media/{id}` with `409`; failed storage deletions retain DB rows with `cleanup_status="failed"` for retry.
- **Bedrock validation**: `boto3` `bedrock-runtime.converse()` with zero hardcoded model default and zero silent fallback. Strict Pydantic schema (`extra="forbid"`, `confidence` ∈ `[0.0, 1.0]` without clamping, `evidence_modality: "visual"`, and job/session ID allow-lists).

---

## 2. End-to-End Processing Pipeline

1. **Ingest**: User records or uploads a cooking video/audio file. FastAPI streams it to **Amazon S3** and records a `MediaAsset` row.
2. **Speech-to-Text**: Backend launches an **Amazon Transcribe** job against the S3 URI and stores timestamped segments (supporting regional English/Hindi/Hinglish options configured via env).
3. **Frame Selection**: For videos, backend extracts selected frames (scene/interval sampling + avoiding blurry duplicates), optionally uploads frames to S3, and indexes their video timestamps.
4. **Visual Analysis (Amazon Bedrock Multimodal)**:
   - **Gesture-to-Measurement Estimator**: Analyzes frames around pouring/spooning/scooping moments to record approximate tools (teaspoon, tablespoon, cup, handful, pinch), visible actions, confidence level, and timestamp.
   - **Cooking Readiness Detector**: Inspects visual state transitions (e.g., softened carrots, reduced milk, thickened gravy, color change, oil separation) with timestamp and confidence.
5. **User Context Additions**:
   - **Additional Text Notes**: Free-form clarifications or tips from the family member.
   - **Additional Audio Notes**: Recorded in browser → uploaded to S3 → transcribed via Amazon Transcribe → merged as dated/labeled note context.
6. **Strands Agents Coordination & Validation**:
   - Coordinates extraction, cross-source fusion (transcript + visual cues + text notes + audio notes), and missing-information validation using structured tools and Pydantic output schemas.
   - Flags uncertain quantities, ambiguous timing, or missing ingredients as `ClarificationItem` records instead of inventing values.
7. **Confirmation Gate**: Final recipe generation runs only after available sources are processed and (when required) user confirmations are submitted or explicitly marked as "keep approximate / by feel".
8. **Final Recipe Persistence**: Saves structured recipe (title, summary, servings if known, ingredients with quantities/estimates/confidence, numbered steps with timestamps & visual cues, tips) in SQLite (PostgreSQL-ready).

---

## 3. Planned Strands Agents Design (`backend/app/agents/`)

Using `strands-agents` (with Amazon Bedrock as model provider):

- **Recipe Coordinator Agent**: Orchestrates the extraction workflow after ingestion artifacts are ready.
- **Planned Agent Tools**:
  - `load_session_context(session_id)`: Loads transcript segments, gesture estimates, readiness cues, text notes, and audio note transcripts.
  - `detect_missing_or_uncertain_items(draft_recipe)`: Checks every ingredient and step for missing amounts, vague units ("thoda sa", "andaaz se"), low-confidence visual estimates, or conflicting cues.
  - `build_clarification_questions(gaps)`: Produces concise, beginner-friendly confirmation questions tied to timestamps and evidence.
  - `compile_verified_recipe(session_id, confirmations)`: Produces the final structured recipe strictly grounded in transcript, visual evidence, and user confirmations.

*(All agent code will be implemented in Phase 5—no mock agent stubs are included in the foundation.)*

---

## 4. Planned Database Schema (SQLite → PostgreSQL Compatible)

To stay portable between SQLite and PostgreSQL:
- Use SQLAlchemy 2.0 `Mapped` declarative types.
- Use `String(36)` UUID primary keys (avoid SQLite-only or Postgres-only ID quirks).
- Use generic `JSON` columns (maps to JSON on SQLite and JSON/JSONB-compatible on PostgreSQL).
- Store timezone-aware UTC `DateTime` timestamps.

| Table | Purpose |
|-------|---------|
| `cooking_sessions` | Top-level workflow container (title, status, cuisine, language, created/updated) |
| `media_assets` | Original video/audio & audio notes (`s3_bucket`, `s3_key`, `mime_type`, `duration_sec`, `kind`) |
| `transcript_segments` | Timestamped speech segments from Amazon Transcribe linked to a `media_asset` |
| `video_frames` | Extracted key frames (`timestamp_sec`, `s3_key`, `selection_reason`) |
| `visual_observations` | Structured outputs from Gesture-to-Measurement Estimator & Cooking Readiness Detector (`category`, `label`, `estimate`, `confidence`, `timestamp_sec`, `raw_evidence`) |
| `user_notes` | Typed text notes & transcribed supplementary audio notes |
| `clarification_items` | Missing quantities / uncertain instructions, status (`pending` / `confirmed` / `kept_approx`), user answer |
| `recipes` | Final beginner-friendly structured recipe (`ingredients_json`, `steps_json`, `cues_json`, `source_summary`, `version`) |

---

## 5. Planned API Surface

| Group | Endpoints |
|-------|-----------|
| Health (Implemented) | `GET /api/health`, `GET /api/health/config` |
| Sessions (Phase 1) | `POST /api/sessions`, `GET /api/sessions`, `GET /api/sessions/{id}` |
| Media Upload (Phase 2) | `POST /api/sessions/{id}/media`, `POST /api/sessions/{id}/audio-notes`, `GET /api/media/{media_id}/url` |
| Notes (Phase 2–3) | `POST /api/sessions/{id}/notes`, `GET /api/sessions/{id}/notes` |
| Processing (Phase 3–5) | `POST /api/sessions/{id}/process`, `GET /api/sessions/{id}/status` |
| Clarifications (Phase 6) | `GET /api/sessions/{id}/clarifications`, `POST /api/sessions/{id}/clarifications/respond` |
| Recipes (Phase 7) | `POST /api/sessions/{id}/recipe/finalize`, `GET /api/recipes`, `GET /api/recipes/{recipe_id}` |

---

## 6. Key Technical Risks & Mitigations

- **Python 3.14 wheel availability**: Locally Python 3.14.3 is installed. Verify `opencv-python-headless`, `strands-agents`, and `pydantic-core` wheels during Phase 1 install; if any wheel lacks 3.14 binaries, create the venv with Python 3.12 or 3.13.
- **Browser WebM/MOV codecs**: `ffmpeg` is not currently installed locally. Installing `ffmpeg` ensures reliable video/audio probing and frame extraction across all recorded browser formats.
- **Transcribe processing time**: Use background tasks (`FastAPI BackgroundTasks` initially) with status polling so hackathon demos remain responsive.
- **Bedrock model access & region**: Keep `BEDROCK_MODEL_ID` and `AWS_REGION` configurable in `.env` (supports cross-region inference profiles such as `us.amazon.nova-pro-v1:0` or `us.anthropic.claude-3-5-sonnet-20241022-v2:0` depending on account enablement).
- **Cost & latency for frame analysis**: Sample sparse, informative key frames (configurable `FRAME_SAMPLE_INTERVAL_SEC` and `MAX_FRAMES_PER_VIDEO`) rather than sending every frame to Bedrock.
