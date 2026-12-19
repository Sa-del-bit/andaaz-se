export type ConfidenceLevel = "high" | "medium" | "low" | "unknown";

export interface HealthResponse {
  status: string;
  service: string;
  environment: string;
  database_backend: string;
}

export interface ConfigReadinessResponse {
  aws_region: string;
  aws_credentials_source: string;
  s3_bucket_configured: boolean;
  bedrock_model_configured: boolean;
  transcribe_language_code: string;
  identify_language: boolean;
}

// Planned domain types for Phases 1–7

export type SessionStatus =
  | "created"
  | "uploading"
  | "processing"
  | "awaiting_clarification"
  | "completed"
  | "failed";

export interface CookingSession {
  id: string;
  title: string;
  status: SessionStatus;
  cuisine?: string;
  language_code?: string;
  created_at: string;
  updated_at: string;
}

export interface MediaAsset {
  id: string;
  session_id: string;
  kind: "primary_video" | "primary_audio" | "audio_note";
  mime_type: string;
  duration_sec?: number;
  created_at: string;
}

export interface TranscriptSegment {
  id: string;
  media_asset_id: string;
  start_sec: number;
  end_sec: number;
  text: string;
  speaker_label?: string;
}

export interface VisualObservation {
  id: string;
  session_id: string;
  category: "gesture_measurement" | "readiness_cue";
  label: string;
  estimate?: string;
  confidence: ConfidenceLevel;
  timestamp_sec: number;
  raw_evidence?: string;
}

export interface ClarificationItem {
  id: string;
  session_id: string;
  field_reference: string;
  question: string;
  reason: string;
  timestamp_sec?: number;
  status: "pending" | "confirmed" | "kept_approx";
  user_answer?: string;
}

export interface RecipeIngredient {
  name: string;
  quantity?: string;
  unit?: string;
  approximate_note?: string;
  confidence: ConfidenceLevel;
  source: "transcript" | "visual" | "note" | "user_confirmed";
  timestamp_sec?: number;
}

export interface RecipeStep {
  step_number: number;
  instruction: string;
  timestamp_sec?: number;
  cooking_cues: string[];
  estimated_duration?: string;
}

export interface Recipe {
  id: string;
  session_id: string;
  title: string;
  summary: string;
  servings?: string;
  ingredients: RecipeIngredient[];
  steps: RecipeStep[];
  created_at: string;
  updated_at: string;
}
