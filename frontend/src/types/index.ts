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
  transcribe_ready: boolean;
  bedrock_model_configured: boolean;
  bedrock_ready: boolean;
  opencv_available: boolean;
  transcribe_language_code: string;
  transcribe_language_options: string[];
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

export type NoteTypeCategory = "ingredient" | "tip" | "correction" | "observation" | "general";

export type TranscriptionSourceType = "original_media" | "audio_note";
export type TranscriptionJobStatus = "queued" | "in_progress" | "completed" | "failed";

export interface TranscriptionJob {
  id: string;
  session_id: string;
  media_asset_id: string;
  job_name: string;
  source_type: TranscriptionSourceType;
  status: TranscriptionJobStatus;
  language_code: string | null;
  identify_language: boolean;
  detected_language: string | null;
  transcript_s3_key: string | null;
  full_text: string | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface UserNote {
  id: string;
  session_id: string;
  media_asset_id: string | null;
  transcription_job_id: string | null;
  input_type: "text" | "audio";
  note_type: string | null;
  source: string;
  content: string | null;
  original_audio_s3_key: string | null;
  created_at: string;
  updated_at: string | null;
}

export interface TranscriptSegment {
  id: string;
  session_id: string;
  media_asset_id: string | null;
  transcription_job_id: string | null;
  start_time: number;
  end_time: number;
  text: string;
  confidence: number | null;
  speaker: string | null;
  language: string | null;
  source: string;
  created_at: string | null;
}

export interface SessionSourcesResponse {
  session_id: string;
  original_transcripts: TranscriptSegment[];
  audio_note_transcripts: TranscriptSegment[];
  audio_notes: UserNote[];
  typed_notes: UserNote[];
  visual_observations: VisualObservation[];
  transcription_jobs: TranscriptionJob[];
}

export type TimestampSource = "decoder_reported" | "fps_derived_estimate" | "unavailable";

export interface VideoFrame {
  id: string;
  session_id: string;
  media_asset_id: string | null;
  analysis_job_id: string | null;
  frame_index: number;
  timestamp: number | null;
  timestamp_source: TimestampSource;
  timestamp_is_estimated: boolean;
  s3_key: string | null;
  storage_type: string;
  width: number | null;
  height: number | null;
  file_size: number | null;
  blur_score: number | null;
  selection_reason: string | null;
  processing_status: string;
  cleanup_status: string;
  cleanup_error: string | null;
  created_at: string | null;
}

export interface VideoAnalysisJob {
  id: string;
  session_id: string;
  media_asset_id: string;
  status: "queued" | "extracting_frames" | "analyzing" | "completed" | "failed";
  mode: "frames_only" | "full_analysis";
  model_id: string | null;
  frame_interval_sec: number;
  max_frames: number;
  frames_extracted: number;
  observations_created: number;
  error_message: string | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface FrameUrlResponse {
  frame_id: string;
  storage_type: string;
  url: string;
  expires_in: number | null;
  timestamp: number | null;
  timestamp_source: TimestampSource;
  timestamp_is_estimated: boolean;
}

export interface ObservationMetadata {
  evidence_modality?: string;
  is_uncertain?: boolean;
  observed_utensil?: string | null;
  observed_action?: string | null;
  estimation_method?: string;
  estimated_min?: number | null;
  estimated_max?: number | null;
  unit?: string | null;
  conflicts_with_transcript?: boolean;
  conflict_note?: string | null;
}

export interface VisualObservation {
  id: string;
  session_id: string;
  frame_id: string;
  media_asset_id: string | null;
  analysis_job_id: string | null;
  transcript_segment_id: string | null;
  category: string | null;
  observation_type: string;
  description: string;
  confidence: number | null;
  evidence_timestamp: number | null;
  evidence_timestamp_source: TimestampSource;
  metadata_json: ObservationMetadata | null;
  supporting_frame_ids: string[];
  source: string;
  created_at: string | null;
}

export interface ObservationEvidenceResponse {
  observation: VisualObservation;
  primary_frame: VideoFrame | null;
  supporting_frames: VideoFrame[];
  linked_transcript_segment: TranscriptSegment | null;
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
