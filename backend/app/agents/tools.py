"""Deterministic evidence-loading and zero-trust validation tools for Phase 5B.

All database reads are strictly scoped to a single ``session_id`` and expose
compact, provenance-rich JSON without ever exposing raw SQLAlchemy sessions or
triggering AWS S3/Transcribe/Bedrock side effects.
"""

from __future__ import annotations

import contextvars
import json
import math
import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session as ORMSession, joinedload, selectinload

from strands import tool

from app.models.clarification import ClarificationItem
from app.models.note import UserNote
from app.models.session import Session as SessionModel
from app.models.transcript import TranscriptSegment
from app.models.video import VisualObservation
from app.models.video_analysis_job import VideoAnalysisJob
from app.schemas.recipe import (
    NON_VISUAL_SENSORY_RE,
    RecipeSourceSummary,
    RecipeSynthesisOutput,
    SourceRef,
)

# Request/task-scoped evidence bundle used by standalone @tool wrappers without
# exposing DB handles. Note: synthesize_recipe() loads evidence deterministically
# and invokes the Strands Agent with tools=[], so it does not bind this ContextVar.
_active_bundle: contextvars.ContextVar[SessionEvidenceBundle | None] = contextvars.ContextVar(
    "andaaz_active_evidence_bundle", default=None
)

# Multi-word phrases handled before single-token extraction.
_PHRASE_NUMBERS: tuple[tuple[re.Pattern[str], float], ...] = (
    (re.compile(r"\btwenty[\s-]+five\b", re.IGNORECASE), 25.0),
    (re.compile(r"\bforty[\s-]+five\b", re.IGNORECASE), 45.0),
    (re.compile(r"\bthree[\s-]+quarters?\b", re.IGNORECASE), 0.75),
    (re.compile(r"\bhalf[\s-]+an?\b", re.IGNORECASE), 0.5),
)

_WORD_NUMBERS: dict[str, float] = {
    "quarter": 0.25,
    "paav": 0.25,
    "pav": 0.25,
    "half": 0.5,
    "aadha": 0.5,
    "adha": 0.5,
    "one": 1.0,
    "ek": 1.0,
    "dedh": 1.5,
    "two": 2.0,
    "do": 2.0,
    "dhai": 2.5,
    "three": 3.0,
    "teen": 3.0,
    "four": 4.0,
    "char": 4.0,
    "chaar": 4.0,
    "five": 5.0,
    "paanch": 5.0,
    "panch": 5.0,
    "six": 6.0,
    "chhe": 6.0,
    "seven": 7.0,
    "saat": 7.0,
    "eight": 8.0,
    "aath": 8.0,
    "nine": 9.0,
    "nau": 9.0,
    "ten": 10.0,
    "das": 10.0,
    "eleven": 11.0,
    "gyarah": 11.0,
    "twelve": 12.0,
    "barah": 12.0,
    "baara": 12.0,
    "fifteen": 15.0,
    "pandrah": 15.0,
    "twenty": 20.0,
    "bees": 20.0,
    "thirty": 30.0,
    "tees": 30.0,
    "forty": 40.0,
    "chalis": 40.0,
    "fifty": 50.0,
    "pachas": 50.0,
    "sixty": 60.0,
    "saath": 60.0,
}

_UNIT_ALIASES: dict[str, str] = {
    "g": "g",
    "gm": "g",
    "gms": "g",
    "gram": "g",
    "grams": "g",
    "kg": "kg",
    "kgs": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
    "mg": "mg",
    "ml": "ml",
    "l": "l",
    "liter": "l",
    "liters": "l",
    "litre": "l",
    "litres": "l",
    "oz": "oz",
    "ounce": "oz",
    "ounces": "oz",
    "lb": "lb",
    "lbs": "lb",
    "pound": "lb",
    "pounds": "lb",
    "cup": "cup",
    "cups": "cup",
    "katori": "katori",
    "bowl": "bowl",
    "bowls": "bowl",
    "glass": "glass",
    "glasses": "glass",
    "plate": "plate",
    "plates": "plate",
    "tsp": "tsp",
    "tsps": "tsp",
    "teaspoon": "tsp",
    "teaspoons": "tsp",
    "tbsp": "tbsp",
    "tbsps": "tbsp",
    "tablespoon": "tbsp",
    "tablespoons": "tbsp",
    "spoon": "spoon",
    "spoons": "spoon",
    "spoonful": "spoon",
    "spoonfuls": "spoon",
    "chammach": "spoon",
    "pinch": "pinch",
    "pinches": "pinch",
    "chutki": "pinch",
    "dash": "dash",
    "clove": "clove",
    "cloves": "clove",
    "piece": "piece",
    "pieces": "piece",
    "sec": "sec",
    "secs": "sec",
    "second": "sec",
    "seconds": "sec",
    "min": "min",
    "mins": "min",
    "minute": "min",
    "minutes": "min",
    "hr": "hr",
    "hrs": "hr",
    "hour": "hr",
    "hours": "hr",
    "c": "c",
    "celsius": "c",
    "centigrade": "c",
    "f": "f",
    "fahrenheit": "f",
    "serving": "serving",
    "servings": "serving",
    "portion": "serving",
    "portions": "serving",
    "people": "serving",
    "person": "serving",
    "persons": "serving",
}

_UNIT_WORDS_PATTERN = "|".join(sorted(_UNIT_ALIASES.keys(), key=len, reverse=True))
_TRAILING_UNIT_RE = re.compile(
    rf"^\s*(?:degrees?\s*)?(?:°\s*)?({_UNIT_WORDS_PATTERN})\b",
    re.IGNORECASE,
)
_TRAILING_RANGE_UNIT_RE = re.compile(
    rf"^\s*(?:[-–—]|\bto\b)\s*\d+(?:\.\d+)?(?:\s+\d+\s*/\s*\d+)?\s*"
    rf"(?:degrees?\s*)?(?:°\s*)?({_UNIT_WORDS_PATTERN})\b",
    re.IGNORECASE,
)
_LEADING_SERVING_RE = re.compile(
    r"\b(?:serves?|servings?|feeds?|yields?)\s*(?:up\s+to\s*)?"
    r"(?:\d+(?:\.\d+)?\s*(?:[-–—]|\bto\b)\s*)?$",
    re.IGNORECASE,
)
_CLAUSE_SPLIT_RE = re.compile(
    r"[,.;|\n]+|\b(?:and|aur|then|phir|after|before|with|plus)\b",
    re.IGNORECASE,
)
_PURE_QUANTITY_RE = re.compile(
    rf"^\s*(?:\d+(?:\.\d+)?(?:\s+\d+\s*/\s*\d+)?|\d+\s*/\s*\d+)"
    rf"(?:\s*(?:[-–—]|\bto\b)\s*\d+(?:\.\d+)?)?"
    rf"(?:\s*(?:degrees?\s*)?(?:°\s*)?(?:{_UNIT_WORDS_PATTERN}))?\s*$",
    re.IGNORECASE,
)
_STEP_LABEL_RE = re.compile(r"\bstep\s+\d+\b", re.IGNORECASE)
_MIXED_FRACTION_RE = re.compile(
    r"(?<![A-Za-z0-9_/])(\d+)\s+(\d+)\s*/\s*(\d+)(?![A-Za-z0-9_/])"
)
_FRACTION_RE = re.compile(r"(?<![A-Za-z0-9_/])(\d+)\s*/\s*(\d+)(?![A-Za-z0-9_/])")
_DEGREE_TEMP_RE = re.compile(r"(?<![A-Za-z0-9_])(\d+(?:\.\d+)?)\s*°\s*([CFcf])\b")
_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_/])(\d+(?:\.\d+)?)(?![A-Za-z0-9_/])")
_WORD_TOKEN_RE = re.compile(r"[a-zA-Z]+")
_NON_ENTITY_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "of",
        "in",
        "to",
        "for",
        "with",
        "fresh",
        "full",
        "fat",
        "whole",
        "ground",
        "chopped",
        "grated",
        "melted",
        "warm",
        "cold",
        "hot",
        "raw",
        "fine",
        "finely",
        "roughly",
        "ingredient",
        "ingredients",
    }
)

_EXPECTED_MODALITY: dict[str, str] = {
    "transcript_segment": "spoken",
    "audio_note_transcript": "spoken",
    "audio_note": "spoken",
    "typed_note": "typed",
    "visual_observation": "visual",
    "clarification": "user_confirmed",
}


class RecipeValidationError(Exception):
    """Raised when model output fails strict schema, provenance, or grounding checks."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        message = "Recipe validation failed:\n" + "\n".join(f"- {err}" for err in errors)
        super().__init__(message)


@dataclass(frozen=True)
class NumericClaim:
    """A numeric value paired with an optional canonical unit and local clause text."""

    value: float
    unit: str | None
    clause: str
    raw_span: str = ""


@dataclass(frozen=True)
class SourceRecord:
    """Canonical record in a session's verified evidence registry."""

    source_type: str
    source_id: str
    modality: str
    text: str
    timestamp_start: float | None = None
    timestamp_end: float | None = None
    timestamp_is_estimated: bool | None = None
    clarification_status: str | None = None
    field_reference: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class SessionEvidenceBundle:
    """Complete source-separated evidence snapshot for a single cooking session."""

    session_id: str
    session_title: str
    original_transcripts: list[dict[str, Any]]
    audio_note_transcripts: list[dict[str, Any]]
    audio_notes: list[dict[str, Any]]
    typed_notes: list[dict[str, Any]]
    visual_observations: list[dict[str, Any]]
    confirmed_clarifications: list[dict[str, Any]]
    kept_approx_clarifications: list[dict[str, Any]]
    pending_clarifications: list[dict[str, Any]]
    dismissed_clarifications: list[dict[str, Any]]
    source_registry: dict[tuple[str, str], SourceRecord]
    dismissed_clarification_ids: set[str]
    summary: RecipeSourceSummary

    @property
    def has_usable_evidence(self) -> bool:
        """True when at least one non-empty piece of cooking evidence is present."""
        return bool(
            self.original_transcripts
            or self.audio_note_transcripts
            or self.visual_observations
            or self.confirmed_clarifications
            or self.kept_approx_clarifications
            or any((n.get("content") or "").strip() for n in self.typed_notes)
            or any((n.get("content") or "").strip() for n in self.audio_notes)
        )

    def to_prompt_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "session_title": self.session_title,
            "source_summary": self.summary.model_dump(),
            "original_transcripts": self.original_transcripts,
            "audio_note_transcripts": self.audio_note_transcripts,
            "audio_notes": self.audio_notes,
            "typed_notes": self.typed_notes,
            "visual_observations": self.visual_observations,
            "clarifications": {
                "confirmed": self.confirmed_clarifications,
                "kept_approx": self.kept_approx_clarifications,
                "pending": self.pending_clarifications,
                "dismissed_historical_only": self.dismissed_clarifications,
            },
        }

    def to_prompt_json(self) -> str:
        return json.dumps(self.to_prompt_dict(), ensure_ascii=False, separators=(",", ":"))


def _reject_non_standard_json_constant(token: str) -> Any:
    raise ValueError(f"Non-standard JSON numeric constant '{token}' is not permitted.")


def _strip_json_fences(raw_text: str) -> str:
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _normalize_unit(unit: str | None) -> str | None:
    if not unit:
        return None
    cleaned = unit.strip().lower().lstrip("°")
    if cleaned.startswith("degree"):
        cleaned = re.sub(r"^degrees?\s*", "", cleaned)
    return _UNIT_ALIASES.get(cleaned, cleaned or None)


def _singularize(token: str) -> str:
    token = token.lower()
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 3 and token.endswith("es"):
        return token[:-2]
    if len(token) > 3 and token.endswith("s"):
        return token[:-1]
    return token


def _entity_tokens(name: str) -> set[str]:
    tokens = {
        _singularize(tok)
        for tok in _WORD_TOKEN_RE.findall(name.lower())
        if tok not in _NON_ENTITY_STOPWORDS and len(tok) >= 2
    }
    return tokens


def _field_ref_matches_ingredient(field_ref: str | None, ingredient_name: str) -> bool:
    if not field_ref:
        return False
    ref_tokens = _entity_tokens(field_ref.replace("ingredients.", " ").replace("_", " "))
    ing_tokens = _entity_tokens(ingredient_name)
    return bool(ref_tokens and ing_tokens and ref_tokens & ing_tokens)


def _numbers_close(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-6)


def _infer_unit(clause: str, start: int, end: int) -> str | None:
    after = clause[end:]
    m_after = _TRAILING_UNIT_RE.match(after)
    if m_after:
        return _normalize_unit(m_after.group(1))
    m_range = _TRAILING_RANGE_UNIT_RE.match(after)
    if m_range:
        return _normalize_unit(m_range.group(1))
    before = clause[:start]
    if _LEADING_SERVING_RE.search(before):
        return "serving"
    return None


def _split_clauses(text: str) -> list[str]:
    """Split text into ingredient/action clauses while keeping pure ``Entity: quantity`` intact."""
    result: list[str] = []
    for segment in _CLAUSE_SPLIT_RE.split(text):
        segment = segment.strip()
        if not segment:
            continue
        if ":" not in segment:
            result.append(segment)
            continue
        parts = [p.strip() for p in segment.split(":") if p.strip()]
        idx = 0
        while idx < len(parts):
            current = parts[idx]
            if (
                idx + 1 < len(parts)
                and not _NUMBER_RE.search(current)
                and _PURE_QUANTITY_RE.match(parts[idx + 1])
            ):
                result.append(f"{current}: {parts[idx + 1]}")
                idx += 2
            else:
                result.append(current)
                idx += 1
    return result


def _mask_span(text: str, start: int, end: int) -> str:
    return text[:start] + (" " * (end - start)) + text[end:]


def _extract_numeric_claims(text: str, *, ignore_step_labels: bool = False) -> list[NumericClaim]:
    """Extract numeric values with canonical units and local clauses.

    Mixed fractions (``1 1/2``) and simple fractions (``1/2``) are parsed once and
    masked out so ``1/2`` is never misinterpreted as two integers ``1`` and ``2``.
    """
    if not text:
        return []

    source_text = _STEP_LABEL_RE.sub(" ", text) if ignore_step_labels else text
    claims: list[NumericClaim] = []

    for clause in _split_clauses(source_text):
        working = clause

        # 1. Mixed fractions (e.g. "1 1/2 cups")
        for match in _MIXED_FRACTION_RE.finditer(working):
            whole, num, den = int(match.group(1)), int(match.group(2)), int(match.group(3))
            if den == 0:
                continue
            val = whole + (num / den)
            unit = _infer_unit(clause, match.start(), match.end())
            claims.append(NumericClaim(val, unit, clause, match.group(0)))
            working = _mask_span(working, match.start(), match.end())

        # 2. Simple fractions (e.g. "1/2 cup")
        for match in _FRACTION_RE.finditer(working):
            num, den = int(match.group(1)), int(match.group(2))
            if den == 0:
                continue
            val = num / den
            unit = _infer_unit(clause, match.start(), match.end())
            claims.append(NumericClaim(val, unit, clause, match.group(0)))
            working = _mask_span(working, match.start(), match.end())

        # 3. Explicit temperatures with degree symbol (e.g. "180°C")
        for match in _DEGREE_TEMP_RE.finditer(working):
            val = float(match.group(1))
            if math.isfinite(val):
                unit = _normalize_unit(match.group(2))
                claims.append(NumericClaim(val, unit, clause, match.group(0)))
            working = _mask_span(working, match.start(), match.end())

        # 4. Plain numbers / decimals
        for match in _NUMBER_RE.finditer(working):
            try:
                val = float(match.group(1))
            except ValueError:
                continue
            if math.isfinite(val):
                unit = _infer_unit(clause, match.start(), match.end())
                claims.append(NumericClaim(val, unit, clause, match.group(0)))
            working = _mask_span(working, match.start(), match.end())

        # 5. Multi-word English phrases (e.g. "twenty-five", "forty five")
        for pattern, val in _PHRASE_NUMBERS:
            for match in pattern.finditer(working):
                unit = _infer_unit(clause, match.start(), match.end())
                claims.append(NumericClaim(val, unit, clause, match.group(0)))
                working = _mask_span(working, match.start(), match.end())

        # 6. Single-word English / Hindi numbers
        for match in _WORD_TOKEN_RE.finditer(working):
            word = match.group(0).lower()
            if word in _WORD_NUMBERS:
                val = _WORD_NUMBERS[word]
                unit = _infer_unit(clause, match.start(), match.end())
                claims.append(NumericClaim(val, unit, clause, match.group(0)))

    return claims


def _extract_numbers(text: str) -> list[float]:
    return [c.value for c in _extract_numeric_claims(text)]


def _units_compatible(claimed_unit: str | None, source_unit: str | None) -> bool:
    if claimed_unit is None:
        return True
    if source_unit is None:
        return False
    return claimed_unit == source_unit


def _clause_matches_entity(clause: str, entity_tokens: set[str]) -> bool:
    if not entity_tokens:
        return True
    clause_tokens = {_singularize(t) for t in _WORD_TOKEN_RE.findall(clause.lower())}
    return bool(clause_tokens & entity_tokens)


def _format_clarification_text(item: ClarificationItem) -> str:
    parts = [item.question]
    if item.user_response:
        parts.append(item.user_response)
    elif item.suggested_value and item.status in {"confirmed", "kept_approx"}:
        parts.append(item.suggested_value)
    return " | ".join(part.strip() for part in parts if part and part.strip())


def load_session_evidence_bundle(db: ORMSession, session_id: str) -> SessionEvidenceBundle:
    """Load strictly session-isolated evidence without modifying data or calling AWS."""
    session_row = db.get(SessionModel, session_id)
    if session_row is None:
        raise ValueError(f"Session '{session_id}' not found.")

    source_registry: dict[tuple[str, str], SourceRecord] = {}
    dismissed_clarification_ids: set[str] = set()

    # 1. Transcript segments (keep original media transcripts distinct from audio-note transcripts)
    segment_rows = db.scalars(
        select(TranscriptSegment)
        .where(TranscriptSegment.session_id == session_id)
        .order_by(TranscriptSegment.start_time.asc(), TranscriptSegment.created_at.asc())
    ).all()

    original_transcripts: list[dict[str, Any]] = []
    audio_note_transcripts: list[dict[str, Any]] = []

    for seg in segment_rows:
        is_audio_note = seg.source == "audio_note"
        source_type = "audio_note_transcript" if is_audio_note else "transcript_segment"
        entry = {
            "source_type": source_type,
            "source_id": seg.id,
            "modality": "spoken",
            "start_time": seg.start_time,
            "end_time": seg.end_time,
            "text": seg.text,
            "speaker": seg.speaker,
            "language": seg.language,
            "confidence": seg.confidence,
            "source": seg.source,
            "media_asset_id": seg.media_asset_id,
        }
        if is_audio_note:
            audio_note_transcripts.append(entry)
        else:
            original_transcripts.append(entry)

        source_registry[(source_type, seg.id)] = SourceRecord(
            source_type=source_type,
            source_id=seg.id,
            modality="spoken",
            text=seg.text,
            timestamp_start=seg.start_time,
            timestamp_end=seg.end_time,
        )

    # 2. User notes (typed vs audio)
    note_rows = db.scalars(
        select(UserNote)
        .where(UserNote.session_id == session_id)
        .order_by(UserNote.created_at.asc())
    ).all()

    typed_notes: list[dict[str, Any]] = []
    audio_notes: list[dict[str, Any]] = []

    for note in note_rows:
        is_audio = note.input_type == "audio"
        source_type = "audio_note" if is_audio else "typed_note"
        modality = "spoken" if is_audio else "typed"
        content = note.content or ""
        entry = {
            "source_type": source_type,
            "source_id": note.id,
            "modality": modality,
            "note_type": note.note_type,
            "source": note.source,
            "content": content,
            "media_asset_id": note.media_asset_id,
            "has_audio_recording": bool(note.original_audio_s3_key or note.media_asset_id),
            "created_at": note.created_at.isoformat() if note.created_at else None,
        }
        if is_audio:
            audio_notes.append(entry)
        else:
            typed_notes.append(entry)

        source_registry[(source_type, note.id)] = SourceRecord(
            source_type=source_type,
            source_id=note.id,
            modality=modality,
            text=content,
        )

    # 3. Visual observations (latest completed full_analysis job per media asset,
    #    or legacy observations where analysis_job_id IS NULL).
    #    Explicit .nullslast() guarantees identical NULL ordering on SQLite & PostgreSQL.
    completed_full_jobs = db.scalars(
        select(VideoAnalysisJob)
        .where(
            VideoAnalysisJob.session_id == session_id,
            VideoAnalysisJob.status == "completed",
            VideoAnalysisJob.mode == "full_analysis",
        )
        .order_by(
            VideoAnalysisJob.completed_at.desc().nullslast(),
            VideoAnalysisJob.created_at.desc(),
            VideoAnalysisJob.id.desc(),
        )
    ).all()

    latest_job_ids_by_media: dict[str, str] = {}
    for job in completed_full_jobs:
        if job.media_asset_id not in latest_job_ids_by_media:
            latest_job_ids_by_media[job.media_asset_id] = job.id
    latest_job_ids = set(latest_job_ids_by_media.values())

    obs_rows = db.scalars(
        select(VisualObservation)
        .options(
            joinedload(VisualObservation.frame),
            selectinload(VisualObservation.supporting_frames),
        )
        .where(VisualObservation.session_id == session_id)
        .order_by(
            VisualObservation.evidence_timestamp.asc().nullslast(),
            VisualObservation.created_at.asc(),
        )
    ).unique().all()

    visual_observations: list[dict[str, Any]] = []
    seen_obs_ids: set[str] = set()
    has_estimated_timestamps = False

    for obs in obs_rows:
        if obs.id in seen_obs_ids:
            continue
        if obs.analysis_job_id is not None and obs.analysis_job_id not in latest_job_ids:
            continue
        seen_obs_ids.add(obs.id)

        frame_ts_estimated = (
            obs.evidence_timestamp_source != "decoder_reported"
            or (obs.frame is not None and bool(obs.frame.timestamp_is_estimated))
        )
        if obs.evidence_timestamp is not None and frame_ts_estimated:
            has_estimated_timestamps = True

        meta = obs.metadata_json if isinstance(obs.metadata_json, dict) else {}
        entry = {
            "source_type": "visual_observation",
            "source_id": obs.id,
            "modality": "visual",
            "category": obs.category,
            "observation_type": obs.observation_type,
            "description": obs.description,
            "confidence": obs.confidence,
            "evidence_timestamp": obs.evidence_timestamp,
            "evidence_timestamp_source": obs.evidence_timestamp_source,
            "timestamp_is_estimated": frame_ts_estimated,
            "frame_id": obs.frame_id,
            "supporting_frame_ids": obs.supporting_frame_ids,
            "transcript_segment_id": obs.transcript_segment_id,
            "metadata": meta,
        }
        visual_observations.append(entry)

        source_registry[("visual_observation", obs.id)] = SourceRecord(
            source_type="visual_observation",
            source_id=obs.id,
            modality="visual",
            text=obs.description,
            timestamp_start=obs.evidence_timestamp,
            timestamp_is_estimated=frame_ts_estimated,
            metadata=meta,
        )

    # 4. Clarifications (strictly separated by status; dismissed excluded from accepted registry)
    clarification_rows = db.scalars(
        select(ClarificationItem)
        .where(ClarificationItem.session_id == session_id)
        .order_by(ClarificationItem.created_at.asc())
    ).all()

    confirmed_clarifications: list[dict[str, Any]] = []
    kept_approx_clarifications: list[dict[str, Any]] = []
    pending_clarifications: list[dict[str, Any]] = []
    dismissed_clarifications: list[dict[str, Any]] = []

    for item in clarification_rows:
        entry = {
            "source_type": "clarification",
            "source_id": item.id,
            "status": item.status,
            "category": item.category,
            "field_reference": item.field_reference,
            "question": item.question,
            "suggested_value": item.suggested_value,
            "user_response": item.user_response,
            "evidence_refs": item.evidence_refs or [],
        }

        if item.status == "confirmed":
            confirmed_clarifications.append(entry)
            source_registry[("clarification", item.id)] = SourceRecord(
                source_type="clarification",
                source_id=item.id,
                modality="user_confirmed",
                text=_format_clarification_text(item),
                clarification_status="confirmed",
                field_reference=item.field_reference,
            )
        elif item.status == "kept_approx":
            kept_approx_clarifications.append(entry)
            source_registry[("clarification", item.id)] = SourceRecord(
                source_type="clarification",
                source_id=item.id,
                modality="user_confirmed",
                text=_format_clarification_text(item),
                clarification_status="kept_approx",
                field_reference=item.field_reference,
            )
        elif item.status == "dismissed":
            # Historical only — NEVER registered as accepted evidence.
            dismissed_clarifications.append(entry)
            dismissed_clarification_ids.add(item.id)
        else:
            pending_clarifications.append(entry)
            source_registry[("clarification", item.id)] = SourceRecord(
                source_type="clarification",
                source_id=item.id,
                modality="user_confirmed",
                text=_format_clarification_text(item),
                clarification_status="pending",
                field_reference=item.field_reference,
            )

    has_transcripts = bool(original_transcripts or audio_note_transcripts)
    has_notes = bool(typed_notes or audio_notes)
    has_visuals = bool(visual_observations)
    has_any_primary = has_transcripts or has_notes or has_visuals
    partial_sources_used = has_any_primary and not (has_transcripts and has_notes and has_visuals)

    summary = RecipeSourceSummary(
        original_transcript_count=len(original_transcripts),
        audio_note_transcript_count=len(audio_note_transcripts),
        audio_note_count=len(audio_notes),
        typed_note_count=len(typed_notes),
        visual_observation_count=len(visual_observations),
        confirmed_clarification_count=len(confirmed_clarifications),
        kept_approx_clarification_count=len(kept_approx_clarifications),
        pending_clarification_count=len(pending_clarifications),
        dismissed_clarification_count=len(dismissed_clarifications),
        has_estimated_timestamps=has_estimated_timestamps,
        partial_sources_used=partial_sources_used,
    )

    return SessionEvidenceBundle(
        session_id=session_row.id,
        session_title=session_row.title,
        original_transcripts=original_transcripts,
        audio_note_transcripts=audio_note_transcripts,
        audio_notes=audio_notes,
        typed_notes=typed_notes,
        visual_observations=visual_observations,
        confirmed_clarifications=confirmed_clarifications,
        kept_approx_clarifications=kept_approx_clarifications,
        pending_clarifications=pending_clarifications,
        dismissed_clarifications=dismissed_clarifications,
        source_registry=source_registry,
        dismissed_clarification_ids=dismissed_clarification_ids,
        summary=summary,
    )


def _find_type_mismatch(
    source_id: str,
    expected_type: str,
    registry: dict[tuple[str, str], SourceRecord],
) -> str | None:
    for (rec_type, rec_id) in registry:
        if rec_id == source_id and rec_type != expected_type:
            return rec_type
    return None


def _validate_source_refs(
    refs: list[SourceRef],
    item_label: str,
    bundle: SessionEvidenceBundle,
    errors: list[str],
    *,
    allow_dismissed: bool,
) -> list[SourceRecord]:
    """Validate ownership, exact source type, modality, and uniqueness for every SourceRef."""
    seen: set[tuple[str, str]] = set()
    resolved: list[SourceRecord] = []

    for ref in refs:
        key = (ref.source_type, ref.source_id)
        if key in seen:
            errors.append(
                f"{item_label}: duplicate source_ref ({ref.source_type}, {ref.source_id})."
            )
            continue
        seen.add(key)

        if ref.source_type == "clarification" and ref.source_id in bundle.dismissed_clarification_ids:
            if not allow_dismissed:
                errors.append(
                    f"{item_label}: dismissed clarification '{ref.source_id}' cannot be cited "
                    "as accepted evidence."
                )
            elif ref.modality != "user_confirmed":
                errors.append(
                    f"{item_label}: dismissed clarification '{ref.source_id}' requires "
                    f"modality='user_confirmed', got '{ref.modality}'."
                )
            continue

        record = bundle.source_registry.get(key)
        if record is None:
            actual_type = _find_type_mismatch(ref.source_id, ref.source_type, bundle.source_registry)
            if actual_type is not None:
                errors.append(
                    f"{item_label}: source_id '{ref.source_id}' has type '{actual_type}', "
                    f"not '{ref.source_type}'."
                )
            else:
                errors.append(
                    f"{item_label}: source_ref ({ref.source_type}, '{ref.source_id}') does not "
                    f"exist in session '{bundle.session_id}'."
                )
            continue

        expected_modality = _EXPECTED_MODALITY.get(record.source_type)
        if expected_modality and ref.modality != expected_modality:
            errors.append(
                f"{item_label}: source_ref ({ref.source_type}, '{ref.source_id}') requires "
                f"modality='{expected_modality}', got '{ref.modality}'."
            )
            continue

        resolved.append(record)

    return resolved


def _record_supports_numeric_claim(
    rec: SourceRecord,
    value: float,
    unit: str | None,
    *,
    ingredient_name: str | None = None,
    allow_uncertain_visual: bool = False,
) -> bool:
    """Verify whether a single cited SourceRecord genuinely supports ``(value, unit)``."""
    norm_unit = _normalize_unit(unit)
    entity_tokens = _entity_tokens(ingredient_name) if ingredient_name else set()

    if rec.source_type == "clarification":
        if rec.clarification_status != "confirmed":
            return False
        if ingredient_name and rec.field_reference:
            if not _field_ref_matches_ingredient(rec.field_reference, ingredient_name):
                return False
        claims = _extract_numeric_claims(rec.text)
        # Confirmed clarification tied explicitly to this ingredient can carry unit
        # in question and bare value in user_response (e.g. "2 or 3 spoons? | 2").
        if ingredient_name and _field_ref_matches_ingredient(rec.field_reference, ingredient_name):
            all_units = {c.unit for c in claims if c.unit is not None}
            for c in claims:
                if _numbers_close(value, c.value):
                    if norm_unit is None or c.unit == norm_unit or norm_unit in all_units:
                        return True
            return False
        for c in claims:
            if _numbers_close(value, c.value) and _units_compatible(norm_unit, c.unit):
                if not ingredient_name or _clause_matches_entity(c.clause, entity_tokens):
                    return True
        return False

    if rec.source_type == "visual_observation":
        meta = rec.metadata
        if not allow_uncertain_visual:
            if meta.get("is_uncertain") is not False:
                return False
            if meta.get("estimation_method") in {"unknown", "insufficient_evidence", None}:
                return False
            emin = meta.get("estimated_min")
            emax = meta.get("estimated_max")
            meta_unit = _normalize_unit(meta.get("unit"))
            if (
                isinstance(emin, (int, float))
                and isinstance(emax, (int, float))
                and math.isfinite(emin)
                and math.isfinite(emax)
                and _numbers_close(float(emin), float(emax))
                and _numbers_close(value, float(emin))
                and _units_compatible(norm_unit, meta_unit)
            ):
                return True
            return False

        # Visual estimate support (precision='estimated' or 'approximate')
        if meta.get("estimation_method") in {"unknown", "insufficient_evidence", None}:
            return False
        meta_unit = _normalize_unit(meta.get("unit"))
        for key in ("estimated_min", "estimated_max"):
            bound = meta.get(key)
            if (
                isinstance(bound, (int, float))
                and math.isfinite(bound)
                and _numbers_close(value, float(bound))
                and _units_compatible(norm_unit, meta_unit)
            ):
                return True
        return False

    # Spoken / typed text source
    for c in _extract_numeric_claims(rec.text):
        if _numbers_close(value, c.value) and _units_compatible(norm_unit, c.unit):
            if ingredient_name:
                if _clause_matches_entity(c.clause, entity_tokens):
                    return True
            else:
                return True
    return False


def _records_support_numeric_claim(
    records: list[SourceRecord],
    value: float,
    unit: str | None,
    *,
    ingredient_name: str | None = None,
    allow_uncertain_visual: bool = False,
) -> bool:
    return any(
        _record_supports_numeric_claim(
            rec,
            value,
            unit,
            ingredient_name=ingredient_name,
            allow_uncertain_visual=allow_uncertain_visual,
        )
        for rec in records
    )


def _has_confirmed_for_ingredient(records: list[SourceRecord], ingredient_name: str) -> bool:
    for rec in records:
        if rec.source_type == "clarification" and rec.clarification_status == "confirmed":
            if not rec.field_reference or _field_ref_matches_ingredient(
                rec.field_reference, ingredient_name
            ):
                return True
    return False


def _has_kept_approx_conflict(
    records: list[SourceRecord],
    bundle: SessionEvidenceBundle,
    ingredient_name: str,
) -> bool:
    if any(
        r.source_type == "clarification" and r.clarification_status == "kept_approx"
        for r in records
    ):
        return True
    for rec in bundle.source_registry.values():
        if rec.source_type == "clarification" and rec.clarification_status == "kept_approx":
            if _field_ref_matches_ingredient(rec.field_reference, ingredient_name):
                return True
    return False


def _validate_free_text_claims(
    text: str,
    records: list[SourceRecord],
    field_label: str,
    errors: list[str],
    *,
    ignore_step_labels: bool = False,
    allow_timestamp: float | None = None,
    allow_uncertain_visual: bool = False,
) -> None:
    for claim in _extract_numeric_claims(text, ignore_step_labels=ignore_step_labels):
        if (
            allow_timestamp is not None
            and claim.unit in {None, "sec"}
            and _numbers_close(claim.value, allow_timestamp)
        ):
            continue
        if not _records_support_numeric_claim(
            records,
            claim.value,
            claim.unit,
            allow_uncertain_visual=allow_uncertain_visual,
        ):
            unit_desc = f" {claim.unit}" if claim.unit else ""
            errors.append(
                f"{field_label}: unsupported numeric claim '{claim.raw_span}' "
                f"({claim.value:g}{unit_desc}) not supported by cited evidence."
            )


def _validate_estimated_timestamp(
    timestamp_value: float | None,
    timestamp_is_estimated: bool | None,
    records: list[SourceRecord],
    item_label: str,
    errors: list[str],
) -> None:
    if timestamp_value is not None and any(
        r.source_type == "visual_observation" and r.timestamp_is_estimated is True
        for r in records
    ):
        if timestamp_is_estimated is not True:
            errors.append(
                f"{item_label}: timestamp_is_estimated must be true (not {timestamp_is_estimated}) "
                "when citing a visual observation with an estimated timestamp."
            )


def validate_recipe_draft_strict(
    raw_json: str,
    bundle: SessionEvidenceBundle,
) -> RecipeSynthesisOutput:
    """Zero-trust deterministic validator. Never repairs or coerces invalid model output."""
    cleaned = _strip_json_fences(raw_json)
    try:
        parsed = json.loads(cleaned, parse_constant=_reject_non_standard_json_constant)
    except (json.JSONDecodeError, ValueError) as exc:
        raise RecipeValidationError([f"Output is not valid JSON: {exc}"]) from exc

    if not isinstance(parsed, dict):
        raise RecipeValidationError(["Output JSON must be an object."])

    try:
        output = RecipeSynthesisOutput.model_validate(parsed)
    except ValidationError as exc:
        schema_errors = []
        for err in exc.errors():
            loc = ".".join(str(part) for part in err.get("loc", ()))
            msg = err.get("msg", "validation error")
            schema_errors.append(f"Schema error at '{loc}': {msg}")
        raise RecipeValidationError(schema_errors) from exc

    errors: list[str] = []

    # 1. Summary must match the verified DB snapshot exactly.
    if output.source_summary != bundle.summary:
        errors.append(
            "source_summary does not match the verified session evidence summary counts."
        )

    # 2. Status consistency (including pending clarifications from DB).
    if bundle.summary.pending_clarification_count > 0 and output.status != "needs_clarification":
        errors.append(
            "status must be 'needs_clarification' when pending clarifications exist."
        )

    # 3. Servings provenance
    if output.servings_text is not None:
        servings_records = _validate_source_refs(
            output.servings_source_refs,
            "servings_text",
            bundle,
            errors,
            allow_dismissed=False,
        )
        if any(
            r.source_type == "clarification" and r.clarification_status == "pending"
            for r in servings_records
        ):
            errors.append(
                "servings_text: pending clarification cannot establish serving counts."
            )
        serving_claims = _extract_numeric_claims(output.servings_text)
        if servings_records:
            for claim in serving_claims:
                claim_unit = claim.unit or "serving"
                if not _records_support_numeric_claim(servings_records, claim.value, claim_unit):
                    errors.append(
                        f"servings_text: serving count '{claim.raw_span}' ({claim.value:g} "
                        f"{claim_unit}) is not supported by servings_source_refs."
                    )

    # 4. Ingredients
    accepted_records_pool: list[SourceRecord] = []
    for idx, ing in enumerate(output.ingredients):
        label = f"ingredients[{idx}] ('{ing.name}')"
        records = _validate_source_refs(
            ing.source_refs, label, bundle, errors, allow_dismissed=False
        )
        if not records:
            continue
        accepted_records_pool.extend(records)

        has_confirmed_for_ing = _has_confirmed_for_ingredient(records, ing.name)
        has_kept_approx = _has_kept_approx_conflict(records, bundle, ing.name)
        has_pending = any(
            r.source_type == "clarification" and r.clarification_status == "pending"
            for r in records
        )

        if has_kept_approx and not has_confirmed_for_ing:
            if not ing.is_uncertain:
                errors.append(
                    f"{label}: kept_approx clarification requires is_uncertain=true unless "
                    "independent confirmed evidence supports an exact value."
                )
            if ing.precision == "exact":
                errors.append(
                    f"{label}: kept_approx clarification cannot be upgraded to precision='exact' "
                    "without explicit confirmed evidence for this ingredient."
                )

        if has_pending and not has_confirmed_for_ing:
            if not ing.is_uncertain:
                errors.append(
                    f"{label}: pending clarification cannot be treated as resolved "
                    "(is_uncertain must be true)."
                )
            if ing.precision == "exact":
                errors.append(
                    f"{label}: pending clarification cannot justify precision='exact'."
                )

        # Reject numeric claims smuggled into ingredient name
        name_claims = _extract_numeric_claims(ing.name)
        for claim in name_claims:
            if not _records_support_numeric_claim(
                records,
                claim.value,
                claim.unit,
                ingredient_name=ing.name,
                allow_uncertain_visual=ing.precision in {"estimated", "approximate"},
            ):
                errors.append(
                    f"{label}: ingredient name contains unsupported numeric claim "
                    f"'{claim.raw_span}'."
                )

        if ing.precision == "exact":
            if ing.numeric_value is not None:
                if not _records_support_numeric_claim(
                    records,
                    ing.numeric_value,
                    ing.unit,
                    ingredient_name=ing.name,
                    allow_uncertain_visual=False,
                ):
                    unit_desc = f" {ing.unit}" if ing.unit else ""
                    errors.append(
                        f"{label}: exact quantity value {ing.numeric_value:g}{unit_desc} is not "
                        "supported for this ingredient/unit by cited evidence."
                    )
            if ing.quantity_text:
                for claim in _extract_numeric_claims(ing.quantity_text):
                    claim_unit = claim.unit or _normalize_unit(ing.unit)
                    if not _records_support_numeric_claim(
                        records,
                        claim.value,
                        claim_unit,
                        ingredient_name=ing.name,
                        allow_uncertain_visual=False,
                    ):
                        unit_desc = f" {claim_unit}" if claim_unit else ""
                        errors.append(
                            f"{label}: exact quantity_text claim '{claim.raw_span}' "
                            f"({claim.value:g}{unit_desc}) is not supported for this "
                            "ingredient/unit by cited evidence."
                        )
        elif ing.precision in {"estimated", "approximate"}:
            for bound_name, bound_val in (
                ("estimated_min", ing.estimated_min),
                ("estimated_max", ing.estimated_max),
            ):
                if bound_val is not None and not _records_support_numeric_claim(
                    records,
                    bound_val,
                    ing.unit,
                    ingredient_name=ing.name,
                    allow_uncertain_visual=True,
                ):
                    unit_desc = f" {ing.unit}" if ing.unit else ""
                    errors.append(
                        f"{label}: {bound_name}={bound_val:g}{unit_desc} is not supported "
                        "by cited evidence or visual observation metadata."
                    )
            if ing.quantity_text:
                for claim in _extract_numeric_claims(ing.quantity_text):
                    claim_unit = claim.unit or _normalize_unit(ing.unit)
                    if not _records_support_numeric_claim(
                        records,
                        claim.value,
                        claim_unit,
                        ingredient_name=ing.name,
                        allow_uncertain_visual=True,
                    ):
                        errors.append(
                            f"{label}: quantity_text claim '{claim.raw_span}' is not supported "
                            "by cited evidence."
                        )

    # 5. Preparation and cooking steps
    for section_name, steps in (
        ("preparation_steps", output.preparation_steps),
        ("cooking_steps", output.cooking_steps),
    ):
        for idx, step in enumerate(steps):
            label = f"{section_name}[{idx}] (step {step.step_number})"
            records = _validate_source_refs(
                step.source_refs, label, bundle, errors, allow_dismissed=False
            )
            if not records:
                continue
            accepted_records_pool.extend(records)

            has_confirmed = any(
                r.source_type == "clarification" and r.clarification_status == "confirmed"
                for r in records
            )
            has_pending = any(
                r.source_type == "clarification" and r.clarification_status == "pending"
                for r in records
            )
            if has_pending and not has_confirmed and not step.is_uncertain:
                errors.append(
                    f"{label}: pending clarification cannot be treated as resolved "
                    "(is_uncertain must be true)."
                )

            if step.duration_text:
                _validate_free_text_claims(
                    step.duration_text,
                    records,
                    f"{label}.duration_text",
                    errors,
                )
            if step.temperature_text:
                _validate_free_text_claims(
                    step.temperature_text,
                    records,
                    f"{label}.temperature_text",
                    errors,
                )
            _validate_free_text_claims(
                step.instruction,
                records,
                f"{label}.instruction",
                errors,
                ignore_step_labels=True,
                allow_timestamp=step.timestamp_start,
                allow_uncertain_visual=step.is_uncertain,
            )
            _validate_estimated_timestamp(
                step.timestamp_start,
                step.timestamp_is_estimated,
                records,
                label,
                errors,
            )

    # 6. Cooking cues
    for idx, cue in enumerate(output.cooking_cues):
        label = f"cooking_cues[{idx}]"
        records = _validate_source_refs(
            cue.source_refs, label, bundle, errors, allow_dismissed=False
        )
        if not records:
            continue
        accepted_records_pool.extend(records)

        if any(
            r.source_type == "clarification" and r.clarification_status == "pending"
            for r in records
        ):
            errors.append(
                f"{label}: pending clarification cannot be cited as an accepted cooking cue."
            )
        if cue.cue_type == "visual" and cue.modality != "visual":
            errors.append(f"{label}: cue_type='visual' requires modality='visual'.")
        if cue.cue_type == "sensory_spoken" and cue.modality == "visual":
            errors.append(f"{label}: cue_type='sensory_spoken' must not use modality='visual'.")
        if (cue.modality == "visual" or cue.cue_type == "visual") and NON_VISUAL_SENSORY_RE.search(
            cue.cue
        ):
            errors.append(
                f"{label}: spoken sensory cue (smell/taste/sound) cannot be attributed to visual "
                "modality."
            )
        _validate_free_text_claims(
            cue.cue,
            records,
            f"{label}.cue",
            errors,
            allow_timestamp=cue.timestamp,
        )
        _validate_estimated_timestamp(
            cue.timestamp,
            cue.timestamp_is_estimated,
            records,
            label,
            errors,
        )

    # 7. Recipe description (check numeric claims against accepted evidence pool)
    if output.description:
        dedup_pool = list(
            {(r.source_type, r.source_id): r for r in accepted_records_pool}.values()
        )
        _validate_free_text_claims(
            output.description,
            dedup_pool,
            "description",
            errors,
        )

    # 8. Uncertainties (may reference dismissed or pending clarifications as conflict/history)
    for idx, item in enumerate(output.uncertainties):
        label = f"uncertainties[{idx}]"
        _validate_source_refs(item.source_refs, label, bundle, errors, allow_dismissed=True)

    # 9. Proposed clarifications
    for idx, item in enumerate(output.proposed_clarifications):
        if item.source_refs:
            label = f"proposed_clarifications[{idx}]"
            _validate_source_refs(item.source_refs, label, bundle, errors, allow_dismissed=True)

    if errors:
        raise RecipeValidationError(errors)

    return output


def set_active_evidence_bundle(
    bundle: SessionEvidenceBundle,
) -> contextvars.Token[SessionEvidenceBundle | None]:
    """Bind a verified session evidence bundle for standalone @tool calls."""
    return _active_bundle.set(bundle)


def reset_active_evidence_bundle(
    token: contextvars.Token[SessionEvidenceBundle | None],
) -> None:
    _active_bundle.reset(token)


@tool
def load_session_evidence() -> str:
    """Return the verified, source-separated evidence bundle for the active cooking session.

    Returns compact JSON preserving source IDs, modalities, timestamp provenance,
    and clarification statuses without exposing database access or AWS services.
    """
    bundle = _active_bundle.get()
    if bundle is None:
        return json.dumps({"error": "No active session evidence bundle is loaded."})
    return bundle.to_prompt_json()


@tool
def validate_recipe_draft(draft_json: str) -> str:
    """Validate a candidate RecipeSynthesisOutput JSON string against session evidence.

    Performs strict schema, source-ownership, source-type, modality, sensory,
    exact-quantity, duration, and temperature checks without mutating the draft.
    """
    bundle = _active_bundle.get()
    if bundle is None:
        return json.dumps(
            {"valid": False, "errors": ["No active session evidence bundle is loaded."]}
        )
    try:
        validate_recipe_draft_strict(draft_json, bundle)
    except RecipeValidationError as exc:
        return json.dumps({"valid": False, "errors": exc.errors}, ensure_ascii=False)
    return json.dumps({"valid": True, "errors": []})
