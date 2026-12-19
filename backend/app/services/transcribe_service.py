from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

import boto3
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    NoCredentialsError,
    PartialCredentialsError,
)
import httpx

from app.core.config import Settings


class TranscribeError(Exception):
    """Base error raised by Amazon Transcribe integration."""


class TranscribeConfigurationError(TranscribeError):
    """Raised when AWS Transcribe credentials, S3 bucket, or mode are unavailable."""


class TranscribeMediaError(TranscribeError):
    """Raised when a media asset cannot be submitted to Amazon Transcribe."""


@dataclass(frozen=True)
class TranscribeJobStatusResult:
    job_name: str
    status: str  # queued | in_progress | completed | failed
    detected_language: str | None = None
    transcript_uri: str | None = None
    failure_reason: str | None = None


@dataclass(frozen=True)
class ParsedSegment:
    start_time: float
    end_time: float
    text: str
    confidence: float | None
    speaker: str | None
    language: str | None


@dataclass(frozen=True)
class ParsedTranscript:
    full_text: str
    language_code: str | None
    segments: list[ParsedSegment]


_AWS_STATUS_MAP: dict[str, str] = {
    "QUEUED": "queued",
    "IN_PROGRESS": "in_progress",
    "COMPLETED": "completed",
    "FAILED": "failed",
}

_MIME_TO_TRANSCRIBE_FORMAT: dict[str, str] = {
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/mp4": "mp4",
    "audio/x-m4a": "m4a",
    "audio/m4a": "m4a",
    "audio/webm": "webm",
    "video/mp4": "mp4",
    "video/webm": "webm",
}

_JOB_NAME_SAFE_RE = re.compile(r"[^0-9A-Za-z._-]+")


def build_unique_job_name(session_id: str, media_id: str, source_type: str) -> str:
    """Create a unique AWS Transcribe job name (<= 200 chars, AWS-safe characters)."""
    prefix = "note" if source_type == "audio_note" else "media"
    raw = f"andaaz-se-{prefix}-{session_id[:8]}-{media_id[:8]}-{uuid4().hex[:8]}"
    return _JOB_NAME_SAFE_RE.sub("-", raw)[:200]


def resolve_transcribe_media_format(file_type: str, file_name: str | None = None) -> str:
    """Map stored MIME type or filename extension to an AWS Transcribe MediaFormat."""
    base_mime = file_type.split(";", 1)[0].strip().lower()
    if base_mime in _MIME_TO_TRANSCRIBE_FORMAT:
        if base_mime == "audio/mp4" and file_name and Path(file_name).suffix.lower() == ".m4a":
            return "m4a"
        return _MIME_TO_TRANSCRIBE_FORMAT[base_mime]
    if file_name:
        ext = Path(file_name).suffix.lower().lstrip(".")
        if ext in {"mp3", "mp4", "wav", "m4a", "webm", "ogg", "flac"}:
            return ext
    raise TranscribeMediaError(
        f"Media format '{file_type}' is not supported by Amazon Transcribe."
    )


def _create_boto_session(settings: Settings) -> boto3.Session:
    session_kwargs: dict[str, Any] = {"region_name": settings.aws_region}
    if settings.aws_profile:
        session_kwargs["profile_name"] = settings.aws_profile
    elif settings.aws_access_key_id and settings.aws_secret_access_key:
        session_kwargs["aws_access_key_id"] = settings.aws_access_key_id
        session_kwargs["aws_secret_access_key"] = settings.aws_secret_access_key
        if settings.aws_session_token:
            session_kwargs["aws_session_token"] = settings.aws_session_token

    try:
        boto_session = boto3.Session(**session_kwargs)
        if boto_session.get_credentials() is None:
            raise TranscribeConfigurationError(
                "AWS credentials are not configured for Amazon Transcribe. Set AWS_PROFILE, "
                "AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY, or an IAM role in the backend environment."
            )
        return boto_session
    except (NoCredentialsError, PartialCredentialsError) as exc:
        raise TranscribeConfigurationError(
            "Incomplete or missing AWS credentials for Amazon Transcribe."
        ) from exc
    except BotoCoreError as exc:
        raise TranscribeConfigurationError(
            f"Failed to initialize AWS session for Transcribe: {exc}"
        ) from exc


def parse_transcribe_output(payload: dict[str, Any]) -> ParsedTranscript:
    """Parse real Amazon Transcribe JSON output into verbatim timestamped segments."""
    results = payload.get("results") or {}
    language_code = results.get("language_code")
    transcripts = results.get("transcripts") or []
    full_text = ""
    if transcripts and isinstance(transcripts[0], dict):
        full_text = str(transcripts[0].get("transcript", "")).strip()

    items: list[dict[str, Any]] = results.get("items") or []
    item_conf_by_id: dict[int, float] = {}
    for item in items:
        item_id = item.get("id")
        alts = item.get("alternatives") or []
        if item_id is not None and alts and "confidence" in alts[0]:
            try:
                item_conf_by_id[int(item_id)] = float(alts[0]["confidence"])
            except (TypeError, ValueError):
                pass

    segments: list[ParsedSegment] = []
    audio_segments = results.get("audio_segments") or []

    if audio_segments:
        for seg in audio_segments:
            text = str(seg.get("transcript", "")).strip()
            if not text:
                continue
            start = float(seg.get("start_time", 0.0))
            end = float(seg.get("end_time", start))
            speaker = seg.get("speaker_label")
            seg_item_ids = seg.get("items") or []
            confs = [
                item_conf_by_id[int(iid)]
                for iid in seg_item_ids
                if isinstance(iid, (int, str)) and str(iid).isdigit() and int(iid) in item_conf_by_id
            ]
            avg_conf = round(sum(confs) / len(confs), 4) if confs else None
            segments.append(
                ParsedSegment(
                    start_time=start,
                    end_time=end,
                    text=text,
                    confidence=avg_conf,
                    speaker=str(speaker) if speaker else None,
                    language=str(language_code) if language_code else None,
                )
            )
    elif items:
        # Fallback: assemble segments from word/punctuation items and optional speaker labels
        speaker_map: dict[str, str] = {}
        speaker_labels = (results.get("speaker_labels") or {}).get("segments") or []
        for spk_seg in speaker_labels:
            label = spk_seg.get("speaker_label")
            for spk_item in spk_seg.get("items") or []:
                st = spk_item.get("start_time")
                if st is not None and label:
                    speaker_map[str(st)] = str(label)

        current_words: list[str] = []
        current_confs: list[float] = []
        seg_start: float | None = None
        seg_end = 0.0
        seg_speaker: str | None = None

        def _flush() -> None:
            nonlocal current_words, current_confs, seg_start, seg_end, seg_speaker
            if current_words and seg_start is not None:
                text = " ".join(current_words).replace(" ,", ",").replace(" .", ".").strip()
                avg_conf = (
                    round(sum(current_confs) / len(current_confs), 4) if current_confs else None
                )
                segments.append(
                    ParsedSegment(
                        start_time=seg_start,
                        end_time=seg_end,
                        text=text,
                        confidence=avg_conf,
                        speaker=seg_speaker,
                        language=str(language_code) if language_code else None,
                    )
                )
            current_words = []
            current_confs = []
            seg_start = None
            seg_speaker = None

        for item in items:
            alts = item.get("alternatives") or []
            content = str(alts[0].get("content", "")) if alts else ""
            item_type = item.get("type")
            if item_type == "punctuation":
                if current_words:
                    current_words[-1] = current_words[-1] + content
                if content in {".", "?", "!"}:
                    _flush()
                continue

            st_raw = item.get("start_time")
            et_raw = item.get("end_time")
            item_spk = speaker_map.get(str(st_raw)) if st_raw is not None else None
            if current_words and item_spk and seg_speaker and item_spk != seg_speaker:
                _flush()

            if seg_start is None and st_raw is not None:
                seg_start = float(st_raw)
                seg_speaker = item_spk
            if et_raw is not None:
                seg_end = float(et_raw)
            if content:
                current_words.append(content)
            if alts and "confidence" in alts[0]:
                try:
                    current_confs.append(float(alts[0]["confidence"]))
                except (TypeError, ValueError):
                    pass

        _flush()

    if not full_text and segments:
        full_text = " ".join(seg.text for seg in segments).strip()

    segments.sort(key=lambda s: (s.start_time, s.end_time))
    return ParsedTranscript(
        full_text=full_text,
        language_code=str(language_code) if language_code else None,
        segments=segments,
    )


class TranscribeService:
    """Real Amazon Transcribe client wrapper using boto3."""

    def __init__(
        self,
        *,
        transcribe_client: Any,
        s3_client: Any | None = None,
        output_bucket_name: str | None = None,
        output_prefix: str = "andaaz-se/transcripts",
        show_speaker_labels: bool = True,
        max_speakers: int = 4,
    ) -> None:
        self._client = transcribe_client
        self._s3_client = s3_client
        self.output_bucket_name = output_bucket_name
        self.output_prefix = output_prefix.strip("/")
        self.show_speaker_labels = show_speaker_labels
        self.max_speakers = max(2, min(max_speakers, 10))

    @classmethod
    def from_settings(cls, settings: Settings) -> TranscribeService:
        boto_session = _create_boto_session(settings)
        return cls(
            transcribe_client=boto_session.client("transcribe"),
            s3_client=boto_session.client("s3"),
            output_bucket_name=settings.s3_bucket_name,
            output_prefix=settings.transcribe_output_prefix,
            show_speaker_labels=settings.transcribe_show_speaker_labels,
            max_speakers=settings.transcribe_max_speakers,
        )

    def build_output_key(self, session_id: str, job_name: str) -> str:
        prefix = self.output_prefix.strip("/")
        return f"{prefix}/{session_id}/{job_name}.json" if prefix else f"{session_id}/{job_name}.json"

    def start_job(
        self,
        *,
        job_name: str,
        media_uri: str,
        media_format: str,
        language_code: str | None = None,
        identify_language: bool = False,
        language_options: list[str] | None = None,
        output_key: str | None = None,
    ) -> TranscribeJobStatusResult:
        kwargs: dict[str, Any] = {
            "TranscriptionJobName": job_name,
            "Media": {"MediaFileUri": media_uri},
            "MediaFormat": media_format,
        }

        if identify_language:
            kwargs["IdentifyLanguage"] = True
            if language_options:
                kwargs["LanguageOptions"] = language_options
        else:
            kwargs["LanguageCode"] = language_code or "en-IN"

        if self.show_speaker_labels:
            kwargs["Settings"] = {
                "ShowSpeakerLabels": True,
                "MaxSpeakerLabels": self.max_speakers,
            }

        if self.output_bucket_name and output_key:
            kwargs["OutputBucketName"] = self.output_bucket_name
            kwargs["OutputKey"] = output_key

        try:
            response = self._client.start_transcription_job(**kwargs)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            message = str(exc.response.get("Error", {}).get("Message", exc))
            if code in {"AccessDeniedException", "UnauthorizedException", "AccessDenied"}:
                raise TranscribeConfigurationError(
                    "Access denied starting Amazon Transcribe job. Verify IAM "
                    "transcribe:StartTranscriptionJob and S3 read/write permissions."
                ) from exc
            if code in {"BadRequestException", "LimitExceededException", "ConflictException"}:
                raise TranscribeMediaError(f"Amazon Transcribe rejected job: {message}") from exc
            raise TranscribeError(f"Amazon Transcribe error ({code}): {message}") from exc
        except (NoCredentialsError, PartialCredentialsError) as exc:
            raise TranscribeConfigurationError(
                "AWS credentials are missing or invalid for Amazon Transcribe."
            ) from exc
        except BotoCoreError as exc:
            raise TranscribeError(f"Amazon Transcribe client error: {exc}") from exc

        job = response.get("TranscriptionJob") or {}
        raw_status = str(job.get("TranscriptionJobStatus", "QUEUED")).upper()
        return TranscribeJobStatusResult(
            job_name=job_name,
            status=_AWS_STATUS_MAP.get(raw_status, "queued"),
            detected_language=job.get("LanguageCode"),
        )

    def get_job_status(self, job_name: str) -> TranscribeJobStatusResult:
        try:
            response = self._client.get_transcription_job(TranscriptionJobName=job_name)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            message = str(exc.response.get("Error", {}).get("Message", exc))
            if code in {"AccessDeniedException", "UnauthorizedException", "AccessDenied"}:
                raise TranscribeConfigurationError(
                    "Access denied reading Amazon Transcribe job status. Verify IAM "
                    "transcribe:GetTranscriptionJob permission."
                ) from exc
            raise TranscribeError(f"Amazon Transcribe status error ({code}): {message}") from exc
        except (NoCredentialsError, PartialCredentialsError) as exc:
            raise TranscribeConfigurationError(
                "AWS credentials are missing or invalid for Amazon Transcribe."
            ) from exc
        except BotoCoreError as exc:
            raise TranscribeError(f"Amazon Transcribe client error: {exc}") from exc

        job = response.get("TranscriptionJob") or {}
        raw_status = str(job.get("TranscriptionJobStatus", "IN_PROGRESS")).upper()
        transcript_info = job.get("Transcript") or {}
        return TranscribeJobStatusResult(
            job_name=job_name,
            status=_AWS_STATUS_MAP.get(raw_status, "in_progress"),
            detected_language=job.get("LanguageCode"),
            transcript_uri=transcript_info.get("TranscriptFileUri"),
            failure_reason=job.get("FailureReason"),
        )

    def fetch_transcript_json(
        self,
        *,
        transcript_s3_key: str | None = None,
        transcript_uri: str | None = None,
    ) -> dict[str, Any]:
        """Read completed Transcribe JSON securely from private S3 or AWS transcript URI."""
        if self._s3_client is not None and self.output_bucket_name and transcript_s3_key:
            try:
                obj = self._s3_client.get_object(
                    Bucket=self.output_bucket_name,
                    Key=transcript_s3_key,
                )
                raw = obj["Body"].read()
                return json.loads(raw.decode("utf-8"))
            except ClientError as exc:
                code = str(exc.response.get("Error", {}).get("Code", ""))
                if code in {"403", "AccessDenied"}:
                    raise TranscribeConfigurationError(
                        "Access denied reading transcript JSON from private S3 bucket."
                    ) from exc
                raise TranscribeError(
                    f"Failed to read transcript JSON from S3 ({code}): {exc}"
                ) from exc
            except (BotoCoreError, json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise TranscribeError(f"Failed to parse transcript JSON from S3: {exc}") from exc

        if transcript_uri:
            try:
                resp = httpx.get(transcript_uri, timeout=30.0)
                resp.raise_for_status()
                return resp.json()
            except (httpx.HTTPError, ValueError) as exc:
                raise TranscribeError(f"Failed to download transcript output: {exc}") from exc

        raise TranscribeError("Completed transcription job did not return a transcript location.")
