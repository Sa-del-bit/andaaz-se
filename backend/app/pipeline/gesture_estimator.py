from __future__ import annotations

from app.pipeline.aligner import FrameContext
from app.services.bedrock_service import (
    BedrockMultimodalService,
    BedrockObservationItem,
    validate_bedrock_observations,
)

GESTURE_SYSTEM_PROMPT = """You are the Gesture-to-Measurement Estimator for Andaaz Se, a traditional recipe preservation system.

Analyze ONLY the provided video frames and aligned spoken transcript snippets.
Your job is to detect visible ingredient-addition gestures, utensils, pouring/scooping actions, and approximate quantities ONLY when visually supported.

Strict Rules:
1. Return ONLY valid JSON matching:
   {"observations": [{
     "category": "gesture_measurement",
     "observation_type": "utensil_addition" | "pouring" | "scooping" | "hand_pinch" | "unclear_addition",
     "description": "Concise factual visual description",
     "evidence_modality": "visual",
     "confidence": 0.0 to 1.0 or null,
     "primary_frame_id": "<exact frame_id from prompt>",
     "supporting_frame_ids": ["<exact frame_id from prompt>"],
     "transcript_segment_id": "<exact segment_id or null>",
     "is_uncertain": true | false,
     "observed_utensil": "spoon" | "tablespoon" | "ladle" | "cup" | "bowl" | "hand" | null,
     "observed_action": "pouring" | "scooping" | "pinching" | "sprinkling" | "stirring" | null,
     "estimation_method": "visual_utensil_count" | "visual_pour_duration" | "insufficient_evidence" | "unknown",
     "estimated_min": number > 0 or null,
     "estimated_max": number > 0 or null,
     "unit": "spoon" | "cup" | "ladle" | "pinch" | null,
     "conflicts_with_transcript": true | false,
     "conflict_note": "string or null"
   }]}
2. NEVER convert vague words like "a little", "some", or "thoda sa" into exact measurements unless the frames visibly show the utensil or pour.
3. If quantity is unclear or occluded, set estimation_method to "unknown" or "insufficient_evidence", estimated_min/estimated_max to null, and is_uncertain to true.
4. Distinguish what you visibly observed (utensil/action) from any estimated range.
5. Do NOT claim taste, smell, aroma, or sound as visually observed.
6. If visual evidence appears to disagree with a spoken transcript count, set conflicts_with_transcript=true and explain clearly in conflict_note without erasing either source.
7. Only use exact Frame IDs and Segment IDs provided in the prompt. If no gesture measurement evidence is visible, return {"observations": []}."""


def _build_gesture_user_prompt(contexts: list[FrameContext]) -> str:
    lines = ["Aligned frame context:"]
    for ctx in contexts:
        ts_label = (
            f"{ctx.timestamp:.2f}s ({ctx.timestamp_source})"
            if ctx.timestamp is not None
            else f"frame #{ctx.frame_index} (timestamp unavailable)"
        )
        lines.append(f"- Frame {ctx.frame_id} at {ts_label}")
        if ctx.nearby_segments:
            for seg in ctx.nearby_segments:
                note = " [SPOKEN SENSORY ONLY — do not emit as visual]" if seg.contains_non_visual_sensory_cue else ""
                lines.append(
                    f'    Transcript segment_id={seg.id} [{seg.start_time:.2f}-{seg.end_time:.2f}s, {seg.source}]: "{seg.text}"{note}'
                )
        else:
            lines.append("    (no nearby transcript segment)")
    lines.append("Return ONLY the JSON object described in the system prompt.")
    return "\n".join(lines)


def estimate_gestures_for_batch(
    *,
    bedrock: BedrockMultimodalService,
    contexts: list[FrameContext],
    frame_images: list[tuple[str, bytes]],
    allowed_segment_ids: set[str],
) -> tuple[list[BedrockObservationItem], list[str]]:
    allowed_frame_ids = {ctx.frame_id for ctx in contexts}
    raw_text = bedrock.analyze_frames_json(
        system_prompt=GESTURE_SYSTEM_PROMPT,
        user_prompt=_build_gesture_user_prompt(contexts),
        frame_images=frame_images,
    )
    accepted, rejected = validate_bedrock_observations(
        raw_text,
        allowed_frame_ids=allowed_frame_ids,
        allowed_segment_ids=allowed_segment_ids,
    )
    # Enforce category boundary for gesture estimator
    filtered: list[BedrockObservationItem] = []
    for item in accepted:
        if item.category != "gesture_measurement":
            rejected.append(
                f"Gesture estimator rejected non-gesture category '{item.category}'."
            )
            continue
        filtered.append(item)
    return filtered, rejected
