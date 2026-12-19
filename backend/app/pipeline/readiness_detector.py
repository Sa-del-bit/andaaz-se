from __future__ import annotations

from app.pipeline.aligner import FrameContext
from app.services.bedrock_service import (
    BedrockMultimodalService,
    BedrockObservationItem,
    validate_bedrock_observations,
)

READINESS_SYSTEM_PROMPT = """You are the Cooking Readiness Detector for Andaaz Se, a traditional recipe preservation system.

Analyze ONLY visible cooking-state cues in the provided video frames (e.g., softened carrots, reduced milk, thickened consistency, browning/colour shift, oil separation, simmering bubbles).

Strict Rules:
1. Return ONLY valid JSON matching:
   {"observations": [{
     "category": "ingredient_softening" | "milk_reduction" | "thickening" | "color_texture" | "stage_transition",
     "observation_type": "readiness_cue",
     "description": "Concise visual state observation grounded in the frames",
     "evidence_modality": "visual",
     "confidence": 0.0 to 1.0 or null,
     "primary_frame_id": "<exact frame_id from prompt>",
     "supporting_frame_ids": ["<exact frame_id from prompt>"],
     "transcript_segment_id": "<exact segment_id or null>",
     "is_uncertain": true | false,
     "observed_utensil": null,
     "observed_action": null,
     "estimation_method": "unknown",
     "estimated_min": null,
     "estimated_max": null,
     "unit": null,
     "conflicts_with_transcript": true | false,
     "conflict_note": "string or null"
   }]}
2. NEVER report smell, aroma, fragrance, taste, flavor, or sound as visually detected. Preserve spoken sensory info only in transcript segments.
3. If the visible cooking stage is ambiguous (e.g. steam obscuring pan), set is_uncertain=true and explain why.
4. Only use exact Frame IDs and Segment IDs provided in the prompt. If no clear visual readiness cue is visible, return {"observations": []}."""


def _build_readiness_user_prompt(contexts: list[FrameContext]) -> str:
    lines = ["Frames ordered chronologically for cooking readiness analysis:"]
    for ctx in contexts:
        ts_label = (
            f"{ctx.timestamp:.2f}s ({ctx.timestamp_source})"
            if ctx.timestamp is not None
            else f"frame #{ctx.frame_index} (timestamp unavailable)"
        )
        lines.append(f"- Frame {ctx.frame_id} at {ts_label}")
        for seg in ctx.nearby_segments:
            sensory_flag = (
                " [SPOKEN SENSORY ONLY — never report as visual]"
                if seg.contains_non_visual_sensory_cue
                else ""
            )
            lines.append(
                f'    Transcript segment_id={seg.id} [{seg.start_time:.2f}-{seg.end_time:.2f}s]: "{seg.text}"{sensory_flag}'
            )
    lines.append("Return ONLY the JSON object described in the system prompt.")
    return "\n".join(lines)


def detect_readiness_for_batch(
    *,
    bedrock: BedrockMultimodalService,
    contexts: list[FrameContext],
    frame_images: list[tuple[str, bytes]],
    allowed_segment_ids: set[str],
) -> tuple[list[BedrockObservationItem], list[str]]:
    allowed_frame_ids = {ctx.frame_id for ctx in contexts}
    raw_text = bedrock.analyze_frames_json(
        system_prompt=READINESS_SYSTEM_PROMPT,
        user_prompt=_build_readiness_user_prompt(contexts),
        frame_images=frame_images,
    )
    accepted, rejected = validate_bedrock_observations(
        raw_text,
        allowed_frame_ids=allowed_frame_ids,
        allowed_segment_ids=allowed_segment_ids,
    )
    filtered: list[BedrockObservationItem] = []
    for item in accepted:
        if item.category == "gesture_measurement":
            rejected.append("Readiness detector rejected gesture_measurement category.")
            continue
        filtered.append(item)
    return filtered, rejected
