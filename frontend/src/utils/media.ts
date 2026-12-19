export const SUPPORTED_EXTENSIONS = [".mp3", ".wav", ".m4a", ".mp4", ".webm"] as const;

export const SUPPORTED_ACCEPT_ATTR =
  "audio/mpeg,audio/mp3,audio/wav,audio/x-wav,audio/mp4,audio/x-m4a,audio/webm,video/mp4,video/webm,.mp3,.wav,.m4a,.mp4,.webm";

const EXTENSION_MIME_MAP: Record<string, string> = {
  ".mp3": "audio/mpeg",
  ".wav": "audio/wav",
  ".m4a": "audio/mp4",
  ".mp4": "video/mp4",
  ".webm": "video/webm",
};

const SUPPORTED_BASE_MIMES = new Set([
  "audio/mpeg",
  "audio/mp3",
  "audio/wav",
  "audio/x-wav",
  "audio/wave",
  "audio/mp4",
  "audio/x-m4a",
  "audio/m4a",
  "audio/webm",
  "video/mp4",
  "video/webm",
]);

export function formatFileSize(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || Number.isNaN(bytes)) {
    return "Unknown size";
  }
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB"];
  let value = bytes / 1024;
  let unitIdx = 0;
  while (value >= 1024 && unitIdx < units.length - 1) {
    value /= 1024;
    unitIdx += 1;
  }
  return `${value.toFixed(value >= 10 ? 1 : 2)} ${units[unitIdx]}`;
}

export function formatDuration(seconds: number): string {
  const safe = Math.max(0, Math.floor(seconds));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function formatFrameTimestamp(
  timestamp: number | null | undefined,
  source: string,
  frameIndex?: number
): { label: string; isEstimated: boolean; tooltip: string } {
  if (timestamp === null || timestamp === undefined || source === "unavailable") {
    return {
      label: frameIndex !== undefined ? `Frame #${frameIndex} (time unavailable)` : "Time unavailable",
      isEstimated: true,
      tooltip: "Neither decoder PTS nor valid FPS metadata was available for this video.",
    };
  }
  if (source === "fps_derived_estimate") {
    return {
      label: `~${formatDuration(timestamp)} (est.)`,
      isEstimated: true,
      tooltip:
        "FPS-derived estimate — video timing may drift on variable-frame-rate (VFR) recordings.",
    };
  }
  return {
    label: formatDuration(timestamp),
    isEstimated: false,
    tooltip: "Timestamp reported directly by the video decoder.",
  };
}

export function inferMimeType(file: File): string {
  const base = file.type.split(";", 1)[0].trim().toLowerCase();
  if (base && SUPPORTED_BASE_MIMES.has(base)) {
    return file.type;
  }
  const dotIdx = file.name.lastIndexOf(".");
  if (dotIdx !== -1) {
    const ext = file.name.slice(dotIdx).toLowerCase();
    if (ext in EXTENSION_MIME_MAP) {
      return EXTENSION_MIME_MAP[ext];
    }
  }
  return file.type || "application/octet-stream";
}

export function isSupportedMediaFile(file: File): boolean {
  const inferred = inferMimeType(file).split(";", 1)[0].trim().toLowerCase();
  if (SUPPORTED_BASE_MIMES.has(inferred)) {
    return true;
  }
  const dotIdx = file.name.lastIndexOf(".");
  if (dotIdx !== -1) {
    return file.name.slice(dotIdx).toLowerCase() in EXTENSION_MIME_MAP;
  }
  return false;
}

export function resolveBackendUrl(rawUrl: string, apiBaseUrl: string): string {
  if (/^https?:\/\//i.test(rawUrl)) {
    return rawUrl;
  }
  const origin = apiBaseUrl.replace(/\/api\/?$/i, "").replace(/\/+$/, "");
  const path = rawUrl.startsWith("/") ? rawUrl : `/${rawUrl}`;
  return `${origin}${path}`;
}

export function mimeTypeToExtension(mimeType: string, fallbackMode: "audio" | "video"): string {
  const base = mimeType.split(";", 1)[0].trim().toLowerCase();
  if (base === "audio/mp4" || base === "audio/x-m4a" || base === "audio/m4a") return "m4a";
  if (base === "video/mp4") return "mp4";
  if (base === "audio/wav" || base === "audio/x-wav") return "wav";
  if (base === "audio/mpeg" || base === "audio/mp3") return "mp3";
  if (base === "audio/webm" || base === "video/webm") return "webm";
  return fallbackMode === "audio" ? "webm" : "webm";
}
