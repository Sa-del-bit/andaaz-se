export type ConfidenceLevel = "high" | "medium" | "low" | "unknown";

export type StorageMode = "local" | "s3";

export interface HealthResponse {
  status: string;
  service: string;
  environment: string;
  database_backend: string;
}

export interface ConfigReadinessResponse {
  aws_region: string;
  aws_credentials_source: string;
  storage_mode: StorageMode;
  local_storage_dir_ready: boolean;
  s3_bucket_configured: boolean;
  bedrock_model_configured: boolean;
  transcribe_language_code: string;
  identify_language: boolean;
}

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
  created_at: string;
  updated_at: string;
}

export type UploadStatus = "pending" | "uploaded" | "failed";

export interface MediaAsset {
  id: string;
  session_id: string;
  file_name: string;
  file_type: string;
  storage_type: string;
  s3_key: string | null;
  file_size: number | null;
  upload_status: UploadStatus;
  created_at: string;
}

export interface MediaUploadTarget {
  upload_url: string;
  method: string;
  headers: Record<string, string>;
  expires_in: number | null;
  storage_key: string;
  storage_type: StorageMode;
}

export interface MediaUploadInitiateResponse {
  media_asset: MediaAsset;
  upload: MediaUploadTarget;
}

export interface MediaDownloadUrlResponse {
  media_id: string;
  storage_type: string;
  url: string;
  expires_in: number | null;
  file_name: string;
  file_type: string;
}

export interface UserNote {
  id: string;
  session_id: string;
  input_type: "text" | "audio";
  content: string | null;
  original_audio_s3_key: string | null;
  created_at: string;
}

export interface TranscriptSegment {
  id: string;
  session_id: string;
  start_time: number;
  end_time: number;
  text: string;
  confidence: number | null;
  speaker: string | null;
  source: string;
}

export interface VisualObservation {
  id: string;
  session_id: string;
  frame_id: string | null;
  observation_type: string;
  description: string;
  confidence: number | null;
  evidence_timestamp: number | null;
  source: string;
}

export interface ClarificationItem {
  id: string;
  session_id: string;
  question: string;
  suggested_value: string | null;
  user_response: string | null;
  status: string;
  source: string;
}

export interface Recipe {
  id: string;
  session_id: string;
  title: string;
  description: string | null;
  ingredients: Array<Record<string, unknown>>;
  preparation_steps: Array<Record<string, unknown>>;
  cooking_steps: Array<Record<string, unknown>>;
  cooking_cues: Array<Record<string, unknown>>;
  uncertainties: Array<Record<string, unknown>>;
  created_at: string;
  updated_at: string;
}
