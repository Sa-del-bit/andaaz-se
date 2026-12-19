import type {
  ClarificationItem,
  ClarificationRespondStatus,
  ClarificationStatus,
  ConfigReadinessResponse,
  CookingSession,
  FrameUrlResponse,
  HealthResponse,
  MediaAsset,
  MediaDownloadUrlResponse,
  MediaUploadInitiateResponse,
  MediaUploadTarget,
  NoteTypeCategory,
  ObservationEvidenceResponse,
  Recipe,
  RecipeFinalizeResponse,
  RecipeSynthesisJob,
  RecipeVersionSummary,
  SessionSourcesResponse,
  TranscriptSegment,
  TranscriptionJob,
  TranscriptionSourceType,
  UserNote,
  VideoAnalysisJob,
  VideoFrame,
  VisualObservation,
} from "../types";
import { inferMimeType, resolveBackendUrl } from "../utils/media";

const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL || "http://localhost:8000/api"
).replace(/\/+$/, "");

async function parseErrorMessage(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") {
      return body.detail;
    }
    if (body.detail && typeof body.detail === "object" && !Array.isArray(body.detail)) {
      const obj = body.detail as { message?: unknown };
      if (typeof obj.message === "string") {
        return obj.message;
      }
    }
    if (Array.isArray(body.detail) && body.detail.length > 0) {
      const first = body.detail[0] as { msg?: string };
      if (first?.msg) return first.msg;
    }
  } catch {
    // Fallback to HTTP status text
  }
  return `Request failed (${response.status}): ${response.statusText}`;
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: {
      ...(init?.body ? { "Content-Type": "application/json" } : {}),
      ...init?.headers,
    },
  });
  if (!response.ok) {
    throw new Error(await parseErrorMessage(response));
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

function uploadBytesWithProgress(
  target: MediaUploadTarget,
  file: File | Blob,
  onProgress?: (percent: number) => void
): Promise<void> {
  const resolvedUrl = resolveBackendUrl(target.upload_url, API_BASE_URL);

  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open(target.method || "PUT", resolvedUrl, true);

    Object.entries(target.headers || {}).forEach(([key, value]) => {
      xhr.setRequestHeader(key, value);
    });

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) {
        const pct = Math.min(100, Math.round((event.loaded / event.total) * 100));
        onProgress(pct);
      }
    };

    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        onProgress?.(100);
        resolve();
        return;
      }
      const targetLabel =
        target.storage_type === "s3" ? "Amazon S3" : "local development storage";
      reject(
        new Error(
          `Upload to ${targetLabel} failed (${xhr.status} ${xhr.statusText || "error"}).`
        )
      );
    };

    xhr.onerror = () => {
      const hint =
        target.storage_type === "s3"
          ? "Check your S3 bucket CORS rules and presigned URL expiration."
          : "Verify the FastAPI backend is running and reachable.";
      reject(new Error(`Network error during upload. ${hint}`));
    };

    xhr.onabort = () => {
      reject(new Error("Upload was canceled."));
    };

    xhr.send(file);
  });
}

export const api = {
  baseUrl: API_BASE_URL,

  getHealth: () => requestJson<HealthResponse>("/health"),
  getConfigReadiness: () => requestJson<ConfigReadinessResponse>("/health/config"),

  listSessions: () => requestJson<CookingSession[]>("/sessions"),
  createSession: (title: string) =>
    requestJson<CookingSession>("/sessions", {
      method: "POST",
      body: JSON.stringify({ title }),
    }),
  deleteSession: (sessionId: string) =>
    requestJson<void>(`/sessions/${sessionId}`, { method: "DELETE" }),

  listSessionMedia: (sessionId: string) =>
    requestJson<MediaAsset[]>(`/sessions/${sessionId}/media`),

  initiateMediaUpload: (
    sessionId: string,
    payload: { file_name: string; file_type: string; file_size: number }
  ) =>
    requestJson<MediaUploadInitiateResponse>(`/sessions/${sessionId}/media/initiate`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  completeMediaUpload: (sessionId: string, mediaId: string, expectedFileSize: number) =>
    requestJson<MediaAsset>(`/sessions/${sessionId}/media/${mediaId}/complete`, {
      method: "POST",
      body: JSON.stringify({ expected_file_size: expectedFileSize }),
    }),

  getMediaDownloadUrl: async (mediaId: string): Promise<MediaDownloadUrlResponse> => {
    const res = await requestJson<MediaDownloadUrlResponse>(`/media/${mediaId}/download-url`);
    return {
      ...res,
      url: resolveBackendUrl(res.url, API_BASE_URL),
    };
  },

  deleteMedia: (mediaId: string) =>
    requestJson<void>(`/media/${mediaId}`, { method: "DELETE" }),

  async uploadSessionMedia(
    sessionId: string,
    file: File,
    onProgress?: (percent: number, stage: "initiating" | "uploading" | "verifying") => void
  ): Promise<MediaAsset> {
    const fileType = inferMimeType(file);
    onProgress?.(0, "initiating");

    const initiated = await api.initiateMediaUpload(sessionId, {
      file_name: file.name,
      file_type: fileType,
      file_size: file.size,
    });

    onProgress?.(0, "uploading");
    await uploadBytesWithProgress(initiated.upload, file, (pct) => {
      onProgress?.(pct, "uploading");
    });

    onProgress?.(100, "verifying");
    return api.completeMediaUpload(sessionId, initiated.media_asset.id, file.size);
  },

  // --- Phase 3: Transcriptions & Source-Aware Notes ---

  startTranscription: (
    sessionId: string,
    mediaId: string,
    payload: {
      language_code?: string;
      identify_language?: boolean;
      source_type?: TranscriptionSourceType;
      force_restart?: boolean;
    }
  ) =>
    requestJson<TranscriptionJob>(`/sessions/${sessionId}/media/${mediaId}/transcribe`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  listTranscriptions: (sessionId: string, sourceType?: TranscriptionSourceType) => {
    const qs = sourceType ? `?source_type=${encodeURIComponent(sourceType)}` : "";
    return requestJson<TranscriptionJob[]>(`/sessions/${sessionId}/transcriptions${qs}`);
  },

  refreshTranscriptionJob: (jobId: string, sessionId?: string) => {
    const qs = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
    return requestJson<TranscriptionJob>(`/transcriptions/${jobId}/refresh${qs}`, {
      method: "POST",
    });
  },

  listTranscriptSegments: (sessionId: string, source?: string) => {
    const qs = source ? `?source=${encodeURIComponent(source)}` : "";
    return requestJson<TranscriptSegment[]>(`/sessions/${sessionId}/transcripts${qs}`);
  },

  getSessionSources: (sessionId: string) =>
    requestJson<SessionSourcesResponse>(`/sessions/${sessionId}/sources`),

  listNotes: (sessionId: string) =>
    requestJson<UserNote[]>(`/sessions/${sessionId}/notes`),

  createTypedNote: (
    sessionId: string,
    payload: { content: string; note_type: NoteTypeCategory }
  ) =>
    requestJson<UserNote>(`/sessions/${sessionId}/notes`, {
      method: "POST",
      body: JSON.stringify({
        input_type: "text",
        content: payload.content,
        note_type: payload.note_type,
      }),
    }),

  createAudioNote: (
    sessionId: string,
    payload: {
      media_asset_id: string;
      note_type?: NoteTypeCategory;
      start_transcription?: boolean;
      language_code?: string;
      identify_language?: boolean;
    }
  ) =>
    requestJson<UserNote>(`/sessions/${sessionId}/notes/audio`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  deleteNote: (sessionId: string, noteId: string) =>
    requestJson<void>(`/sessions/${sessionId}/notes/${noteId}`, {
      method: "DELETE",
    }),

  // --- Phase 4: Video Intelligence ---

  startVideoAnalysis: (
    sessionId: string,
    mediaId: string,
    payload: {
      mode: "frames_only" | "full_analysis";
      frame_interval_sec?: number;
      max_frames?: number;
      force_restart?: boolean;
    }
  ) =>
    requestJson<VideoAnalysisJob>(`/sessions/${sessionId}/media/${mediaId}/analyze`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  listAnalysisJobs: (sessionId: string) =>
    requestJson<VideoAnalysisJob[]>(`/sessions/${sessionId}/analysis-jobs`),

  getAnalysisJob: (jobId: string, sessionId?: string) => {
    const qs = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
    return requestJson<VideoAnalysisJob>(`/analysis-jobs/${jobId}${qs}`);
  },

  listSessionFrames: (sessionId: string, analysisJobId?: string) => {
    const qs = analysisJobId ? `?analysis_job_id=${encodeURIComponent(analysisJobId)}` : "";
    return requestJson<VideoFrame[]>(`/sessions/${sessionId}/frames${qs}`);
  },

  getFrameUrl: async (frameId: string, sessionId?: string): Promise<FrameUrlResponse> => {
    const qs = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
    const res = await requestJson<FrameUrlResponse>(`/frames/${frameId}/url${qs}`);
    return {
      ...res,
      url: resolveBackendUrl(res.url, API_BASE_URL),
    };
  },

  listObservations: (sessionId: string, category?: string) => {
    const qs = category ? `?category=${encodeURIComponent(category)}` : "";
    return requestJson<VisualObservation[]>(`/sessions/${sessionId}/observations${qs}`);
  },

  listGestureEstimates: (sessionId: string) =>
    requestJson<VisualObservation[]>(`/sessions/${sessionId}/estimates`),

  getObservationEvidence: (observationId: string, sessionId?: string) => {
    const qs = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
    return requestJson<ObservationEvidenceResponse>(
      `/observations/${observationId}/evidence${qs}`
    );
  },

  // --- Phase 5C: Recipe Synthesis, Versioning, Clarifications & Finalization ---

  startRecipeSynthesis: (sessionId: string, payload?: { force_resynthesize?: boolean }) =>
    requestJson<RecipeSynthesisJob>(`/sessions/${sessionId}/recipes/synthesize`, {
      method: "POST",
      body: JSON.stringify({ force_resynthesize: Boolean(payload?.force_resynthesize) }),
    }),

  listSynthesisJobs: (sessionId: string) =>
    requestJson<RecipeSynthesisJob[]>(`/sessions/${sessionId}/synthesis-jobs`),

  getSynthesisJob: (jobId: string, sessionId?: string) => {
    const qs = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
    return requestJson<RecipeSynthesisJob>(`/synthesis-jobs/${jobId}${qs}`);
  },

  listRecipes: (sessionId: string) =>
    requestJson<RecipeVersionSummary[]>(`/sessions/${sessionId}/recipes`),

  getLatestRecipe: (sessionId: string) =>
    requestJson<Recipe>(`/sessions/${sessionId}/recipes/latest`),

  getRecipe: (sessionId: string, recipeId: string) =>
    requestJson<Recipe>(`/sessions/${sessionId}/recipes/${recipeId}`),

  listClarifications: (sessionId: string, status?: ClarificationStatus) => {
    const qs = status ? `?status=${encodeURIComponent(status)}` : "";
    return requestJson<ClarificationItem[]>(`/sessions/${sessionId}/clarifications${qs}`);
  },

  respondToClarification: (
    sessionId: string,
    clarificationId: string,
    payload: { status: ClarificationRespondStatus; user_response?: string | null }
  ) =>
    requestJson<ClarificationItem>(
      `/sessions/${sessionId}/clarifications/${clarificationId}`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
      }
    ),

  finalizeRecipe: (sessionId: string, recipeId: string) =>
    requestJson<RecipeFinalizeResponse>(
      `/sessions/${sessionId}/recipes/${recipeId}/finalize`,
      { method: "POST" }
    ),
};
