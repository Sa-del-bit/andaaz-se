from __future__ import annotations

from dataclasses import dataclass
import re

from app.models import TranscriptSegment, VideoFrame

_SENSORY_PATTERNS = re.compile(
    r"\b(smell|smells|smelling|aroma|fragrant|fragrance|taste|tastes|tasting|"
    r"sizzle|sizzling|sound|sounds|crackle|crackling|khushboo|swaad|awaaz)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class AlignedSegment:
    id: str
    start_time: float
    end_time: float
    text: str
    source: str
    contains_non_visual_sensory_cue: bool


@dataclass(frozen=True)
class FrameContext:
    frame_id: str
    frame_index: int
    timestamp: float | None
    timestamp_source: str
    timestamp_is_estimated: bool
    nearby_segments: list[AlignedSegment]


def has_non_visual_sensory_cue(text: str) -> bool:
    """Detect spoken taste/smell/sound terms so they stay labeled transcript-only."""
    return bool(_SENSORY_PATTERNS.search(text))


def align_frames_with_transcripts(
    frames: list[VideoFrame],
    segments: list[TranscriptSegment],
    *,
    window_sec: float = 4.0,
) -> list[FrameContext]:
    """Pair each extracted VideoFrame with nearby TranscriptSegment rows."""
    contexts: list[FrameContext] = []
    for frame in frames:
        nearby: list[AlignedSegment] = []
        if frame.timestamp is not None:
            low = frame.timestamp - window_sec
            high = frame.timestamp + window_sec
            for seg in segments:
                if seg.end_time >= low and seg.start_time <= high:
                    nearby.append(
                        AlignedSegment(
                            id=seg.id,
                            start_time=seg.start_time,
                            end_time=seg.end_time,
                            text=seg.text,
                            source=seg.source,
                            contains_non_visual_sensory_cue=has_non_visual_sensory_cue(seg.text),
                        )
                    )
        contexts.append(
            FrameContext(
                frame_id=frame.id,
                frame_index=frame.frame_index,
                timestamp=frame.timestamp,
                timestamp_source=frame.timestamp_source,
                timestamp_is_estimated=frame.timestamp_is_estimated,
                nearby_segments=nearby,
            )
        )
    return contexts
