import type {
  ConfigReadinessResponse,
  CookingSession,
  HealthResponse,
  MediaAsset,
  MediaDownloadUrlResponse,
  MediaUploadInitiateResponse,
  MediaUploadTarget,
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
};
