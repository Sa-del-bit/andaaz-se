from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
from typing import Literal

TimestampSource = Literal["decoder_reported", "fps_derived_estimate", "unavailable"]


class FrameExtractionError(Exception):
    """Raised when a video file cannot be opened, decoded, or sampled safely."""


@dataclass(frozen=True)
class ExtractedFrame:
    frame_index: int
    timestamp: float | None
    timestamp_source: TimestampSource
    timestamp_is_estimated: bool
    width: int
    height: int
    blur_score: float
    selection_reason: str
    jpeg_bytes: bytes


@dataclass(frozen=True)
class TargetCandidate:
    timestamp: float
    reason: str  # "transcript_cue" | "interval"


def _is_valid_positive(value: float) -> bool:
    return math.isfinite(value) and value > 0.0


def build_sampling_plan(
    *,
    duration_sec: float | None,
    interval_sec: int,
    max_frames: int,
    transcript_timestamps: list[float] | None = None,
    min_spacing_sec: float = 1.0,
) -> list[TargetCandidate]:
    """Build a deduplicated sampling plan strictly capped at `max_frames`.

    Transcript-aligned cues take priority over baseline interval samples so
    action moments are preserved without exceeding the cost cap.
    """
    if max_frames <= 0:
        return []
    safe_interval = max(1, interval_sec)

    chosen: list[TargetCandidate] = []

    def _too_close(ts: float) -> bool:
        return any(abs(existing.timestamp - ts) < min_spacing_sec for existing in chosen)

    # 1. Priority: transcript cue timestamps (sorted)
    if transcript_timestamps:
        cleaned = sorted(
            ts
            for ts in transcript_timestamps
            if math.isfinite(ts) and ts >= 0.0 and (duration_sec is None or ts <= duration_sec)
        )
        for ts in cleaned:
            if len(chosen) >= max_frames:
                break
            if not _too_close(ts):
                chosen.append(TargetCandidate(timestamp=round(ts, 3), reason="transcript_cue"))

    # 2. Fill remaining budget evenly with interval candidates across full video duration
    remaining = max_frames - len(chosen)
    if remaining > 0 and duration_sec is not None and duration_sec > 0.0:
        interval_points: list[float] = []
        t = 0.0
        while t <= duration_sec:
            interval_points.append(round(t, 3))
            t += safe_interval
        if not interval_points:
            interval_points = [0.0]

        # Remove points too close to already selected transcript cues
        available = [pt for pt in interval_points if not _too_close(pt)]
        if len(available) > remaining:
            # Thin evenly across the full duration
            step = (len(available) - 1) / max(1, remaining - 1) if remaining > 1 else 0
            selected_idx = (
                [round(i * step) for i in range(remaining)] if remaining > 1 else [0]
            )
            available = [available[idx] for idx in sorted(set(selected_idx))]

        for pt in available:
            if len(chosen) >= max_frames:
                break
            if not _too_close(pt):
                chosen.append(TargetCandidate(timestamp=pt, reason="interval"))

    chosen.sort(key=lambda c: c.timestamp)
    return chosen[:max_frames]


def _resolve_timestamp(
    *,
    frame_index: int,
    raw_pos_msec: float,
    fps: float | None,
    last_decoder_ts: float | None,
    force_estimated: bool = False,
) -> tuple[float | None, TimestampSource, bool, float | None]:
    """Return `(timestamp, source, is_estimated, updated_last_decoder_ts)`.

    Never claims `frame_index / fps` is exact; labels it explicitly as
    `fps_derived_estimate` (`timestamp_is_estimated=True`).
    """
    if not force_estimated and math.isfinite(raw_pos_msec) and raw_pos_msec >= 0.0:
        candidate = round(raw_pos_msec / 1000.0, 3)
        is_monotonic = (
            (last_decoder_ts is None and (frame_index == 0 or candidate > 0.0))
            or (last_decoder_ts is not None and candidate > last_decoder_ts)
        )
        if is_monotonic:
            return candidate, "decoder_reported", False, candidate

    if fps is not None and _is_valid_positive(fps):
        est = round(frame_index / fps, 3)
        return est, "fps_derived_estimate", True, last_decoder_ts

    return None, "unavailable", True, last_decoder_ts


def _compute_blur_score(cv2, frame_bgr) -> float:
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def _compute_histogram(cv2, frame_bgr):
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    hist = cv2.calcHist([gray], [0], None, [64], [0, 256])
    cv2.normalize(hist, hist)
    return hist


def _resize_and_encode(cv2, frame_bgr, max_dimension: int, jpeg_quality: int) -> tuple[bytes, int, int]:
    h, w = frame_bgr.shape[:2]
    if h <= 0 or w <= 0:
        raise FrameExtractionError("Decoded video frame has invalid dimensions.")
    if max(h, w) > max_dimension:
        scale = max_dimension / float(max(h, w))
        new_w = max(1, int(round(w * scale)))
        new_h = max(1, int(round(h * scale)))
        frame_bgr = cv2.resize(frame_bgr, (new_w, new_h), interpolation=cv2.INTER_AREA)
        h, w = frame_bgr.shape[:2]

    ok, encoded = cv2.imencode(
        ".jpg",
        frame_bgr,
        [int(cv2.IMWRITE_JPEG_QUALITY), max(30, min(95, int(jpeg_quality)))],
    )
    if not ok:
        raise FrameExtractionError("Failed to encode extracted video frame as JPEG.")
    return encoded.tobytes(), int(w), int(h)


def extract_key_frames(
    video_path: Path,
    *,
    interval_sec: int = 3,
    max_frames: int = 24,
    max_dimension: int = 1024,
    jpeg_quality: int = 82,
    blur_threshold: float = 60.0,
    transcript_timestamps: list[float] | None = None,
    duplicate_corr_threshold: float = 0.992,
    simulate_missing_pts: bool = False,
) -> list[ExtractedFrame]:
    """Extract capped, timestamp-provenance-tracked JPEG key frames from a local video file.

    Uses sequential `cap.grab()` (skipping unnecessary decoding) with selective
    `cap.retrieve()` to keep memory flat and avoid WebM/VFR random-seek glitches.
    """
    try:
        import cv2
    except ImportError as exc:
        raise FrameExtractionError(
            "OpenCV (opencv-python-headless) is not installed in this environment."
        ) from exc

    if not video_path.is_file() or video_path.stat().st_size <= 0:
        raise FrameExtractionError("Video file is missing or empty.")

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        cap.release()
        raise FrameExtractionError(
            "Could not open video file (corrupt file or unsupported codec). "
            "If this is a browser WebM recording, consider installing ffmpeg."
        )

    try:
        raw_fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        fps = raw_fps if _is_valid_positive(raw_fps) else None
        raw_count = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0)
        frame_count = int(raw_count) if math.isfinite(raw_count) and raw_count > 0 else None
        duration_sec = (frame_count / fps) if (frame_count is not None and fps is not None) else None

        plan = build_sampling_plan(
            duration_sec=duration_sec,
            interval_sec=interval_sec,
            max_frames=max_frames,
            transcript_timestamps=transcript_timestamps,
        )

        # If metadata couldn't tell duration, fall back to sequential stride sampling.
        stride_frames = int(round(fps * max(1, interval_sec))) if fps else 30

        selected: list[ExtractedFrame] = []
        fallback_blurry: list[ExtractedFrame] = []
        last_hist = None
        last_decoder_ts: float | None = None
        plan_idx = 0
        frame_index = 0
        decoded_any = False

        while len(selected) < max_frames:
            grabbed = cap.grab()
            if not grabbed:
                break

            decoded_any = True
            should_sample = False
            reason = "interval"

            if plan:
                if plan_idx >= len(plan):
                    break
                target_ts = plan[plan_idx].timestamp
                # Estimate current position purely to decide whether to call retrieve()
                cur_pos_ms = float(cap.get(cv2.CAP_PROP_POS_MSEC) or 0.0)
                cur_ts = (
                    (cur_pos_ms / 1000.0)
                    if (not simulate_missing_pts and math.isfinite(cur_pos_ms) and cur_pos_ms > 0.0)
                    else ((frame_index / fps) if fps else None)
                )
                if cur_ts is not None and cur_ts + 1e-6 >= target_ts:
                    should_sample = True
                    reason = plan[plan_idx].reason
                    plan_idx += 1
                    # Advance past any targets already behind cur_ts
                    while plan_idx < len(plan) and plan[plan_idx].timestamp < cur_ts - 0.5:
                        plan_idx += 1
                elif cur_ts is None and (frame_index % stride_frames == 0):
                    should_sample = True
                    reason = "interval_stride"
                    plan_idx += 1
            else:
                if frame_index % stride_frames == 0:
                    should_sample = True
                    reason = "interval_stride"

            if should_sample:
                ok, frame_bgr = cap.retrieve()
                if ok and frame_bgr is not None:
                    raw_pos_ms = float(cap.get(cv2.CAP_PROP_POS_MSEC) or -1.0)
                    ts, ts_source, ts_est, last_decoder_ts = _resolve_timestamp(
                        frame_index=frame_index,
                        raw_pos_msec=raw_pos_ms,
                        fps=fps,
                        last_decoder_ts=last_decoder_ts,
                        force_estimated=simulate_missing_pts,
                    )

                    blur_score = _compute_blur_score(cv2, frame_bgr)
                    hist = _compute_histogram(cv2, frame_bgr)

                    is_duplicate = False
                    if last_hist is not None and reason != "transcript_cue":
                        corr = float(cv2.compareHist(last_hist, hist, cv2.HISTCMP_CORREL))
                        if corr >= duplicate_corr_threshold:
                            is_duplicate = True

                    if not is_duplicate:
                        jpeg_bytes, w, h = _resize_and_encode(
                            cv2, frame_bgr, max_dimension, jpeg_quality
                        )
                        ef = ExtractedFrame(
                            frame_index=frame_index,
                            timestamp=ts,
                            timestamp_source=ts_source,
                            timestamp_is_estimated=ts_est,
                            width=w,
                            height=h,
                            blur_score=round(blur_score, 2),
                            selection_reason=reason,
                            jpeg_bytes=jpeg_bytes,
                        )
                        if blur_score >= blur_threshold or reason == "transcript_cue":
                            selected.append(ef)
                            last_hist = hist
                        elif len(fallback_blurry) < max_frames:
                            fallback_blurry.append(ef)

            frame_index += 1

        if not decoded_any:
            raise FrameExtractionError("Video contains no decodable frames.")

        # If every frame fell below blur_threshold (e.g., soft lighting / synthetic clip), keep sharpest
        if not selected and fallback_blurry:
            fallback_blurry.sort(key=lambda f: f.blur_score, reverse=True)
            for ef in sorted(fallback_blurry[:max_frames], key=lambda f: f.frame_index):
                selected.append(
                    ExtractedFrame(
                        frame_index=ef.frame_index,
                        timestamp=ef.timestamp,
                        timestamp_source=ef.timestamp_source,
                        timestamp_is_estimated=ef.timestamp_is_estimated,
                        width=ef.width,
                        height=ef.height,
                        blur_score=ef.blur_score,
                        selection_reason="sharpness_fallback",
                        jpeg_bytes=ef.jpeg_bytes,
                    )
                )

        if not selected:
            raise FrameExtractionError("No usable frames could be extracted from the video.")

        return selected[:max_frames]
    finally:
        cap.release()
