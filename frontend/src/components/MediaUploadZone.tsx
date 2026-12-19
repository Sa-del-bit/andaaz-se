import { useRef, useState, type ChangeEvent, type DragEvent, type KeyboardEvent } from "react";
import {
  AlertCircle,
  CheckCircle2,
  FileAudio,
  FileVideo,
  Loader2,
  UploadCloud,
  X,
} from "lucide-react";
import { api } from "../services/api";
import type { MediaAsset, StorageMode } from "../types";
import {
  SUPPORTED_ACCEPT_ATTR,
  formatFileSize,
  inferMimeType,
  isSupportedMediaFile,
} from "../utils/media";

interface MediaUploadZoneProps {
  sessionId: string;
  storageMode: StorageMode;
  onUploaded: (asset: MediaAsset) => void;
}

type UploadStage = "idle" | "initiating" | "uploading" | "verifying" | "success" | "error";

export function MediaUploadZone({
  sessionId,
  storageMode,
  onUploaded,
}: MediaUploadZoneProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [stage, setStage] = useState<UploadStage>("idle");
  const [progress, setProgress] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [lastUploaded, setLastUploaded] = useState<MediaAsset | null>(null);

  const isBusy = stage === "initiating" || stage === "uploading" || stage === "verifying";

  function handleCandidateFile(file: File | null) {
    if (!file) return;
    setError(null);
    setLastUploaded(null);
    if (!isSupportedMediaFile(file)) {
      setSelectedFile(null);
      setStage("error");
      setError(
        `Unsupported file format (${file.type || file.name}). Please choose MP3, WAV, M4A, MP4, or WebM.`
      );
      return;
    }
    if (file.size === 0) {
      setSelectedFile(null);
      setStage("error");
      setError("The selected file is empty.");
      return;
    }
    setSelectedFile(file);
    setStage("idle");
    setProgress(0);
  }

  function handleInputChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0] ?? null;
    handleCandidateFile(file);
    event.target.value = "";
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    if (isBusy) return;
    handleCandidateFile(event.dataTransfer.files?.[0] ?? null);
  }

  function handleKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (isBusy) return;
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      inputRef.current?.click();
    }
  }

  async function handleUpload() {
    if (!selectedFile || isBusy) return;
    setError(null);
    setLastUploaded(null);
    try {
      const asset = await api.uploadSessionMedia(sessionId, selectedFile, (pct, currentStage) => {
        setProgress(pct);
        setStage(currentStage);
      });
      setStage("success");
      setLastUploaded(asset);
      setSelectedFile(null);
      onUploaded(asset);
    } catch (err) {
      setStage("error");
      setError(err instanceof Error ? err.message : "Upload failed.");
    }
  }

  const isVideo = selectedFile ? inferMimeType(selectedFile).startsWith("video/") : false;
  const targetLabel = storageMode === "s3" ? "Amazon S3 (private)" : "Local Dev Storage";

  return (
    <div className="space-y-4">
      <div
        role="button"
        tabIndex={isBusy ? -1 : 0}
        aria-label="Drop cooking audio or video file here, or press Enter to browse"
        aria-disabled={isBusy}
        onDragOver={(e) => {
          e.preventDefault();
          if (!isBusy) setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={handleDrop}
        onKeyDown={handleKeyDown}
        onClick={() => {
          if (!isBusy) inputRef.current?.click();
        }}
        className={`flex cursor-pointer flex-col items-center justify-center rounded-2xl border-2 border-dashed px-6 py-10 text-center transition focus:outline-none focus:ring-2 focus:ring-amber-500/30 ${
          dragging
            ? "border-amber-500 bg-amber-50"
            : "border-stone-300 bg-stone-50/70 hover:border-amber-400 hover:bg-amber-50/40"
        } ${isBusy ? "cursor-not-allowed opacity-70" : ""}`}
      >
        <input
          ref={inputRef}
          type="file"
          accept={SUPPORTED_ACCEPT_ATTR}
          onChange={handleInputChange}
          disabled={isBusy}
          className="hidden"
          aria-label="Browse media files"
        />
        <div className="flex h-12 w-12 items-center justify-center rounded-full bg-amber-100 text-amber-700">
          <UploadCloud className="h-6 w-6" />
        </div>
        <p className="mt-3 text-sm font-semibold text-stone-900">
          Drag and drop your cooking video or audio here
        </p>
        <p className="mt-1 text-xs text-stone-500">
          Supported: MP3, WAV, M4A, MP4, WebM • Destination: <strong>{targetLabel}</strong>
        </p>
        <button
          type="button"
          disabled={isBusy}
          onClick={(e) => {
            e.stopPropagation();
            inputRef.current?.click();
          }}
          className="mt-4 rounded-xl border border-stone-300 bg-white px-4 py-2 text-xs font-semibold text-stone-800 shadow-xs transition hover:border-amber-400 hover:text-amber-800 focus:outline-none focus:ring-2 focus:ring-amber-500/30 disabled:opacity-50"
        >
          Browse Files
        </button>
      </div>

      {selectedFile && (
        <div className="rounded-xl border border-stone-200 bg-stone-50 p-4">
          <div className="flex items-start justify-between gap-3">
            <div className="flex min-w-0 items-center gap-3">
              <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-white text-amber-700 ring-1 ring-stone-200">
                {isVideo ? <FileVideo className="h-5 w-5" /> : <FileAudio className="h-5 w-5" />}
              </div>
              <div className="min-w-0">
                <p className="truncate text-sm font-medium text-stone-900">{selectedFile.name}</p>
                <p className="text-xs text-stone-500">
                  {inferMimeType(selectedFile)} • {formatFileSize(selectedFile.size)}
                </p>
              </div>
            </div>
            {!isBusy && (
              <button
                type="button"
                onClick={() => {
                  setSelectedFile(null);
                  setStage("idle");
                  setProgress(0);
                }}
                aria-label="Remove selected file"
                className="rounded-lg p-1 text-stone-400 hover:bg-stone-200 hover:text-stone-700"
              >
                <X className="h-4 w-4" />
              </button>
            )}
          </div>

          {isBusy && (
            <div className="mt-4 space-y-1.5">
              <div className="flex items-center justify-between text-xs font-medium text-stone-600">
                <span className="flex items-center gap-1.5">
                  <Loader2 className="h-3.5 w-3.5 animate-spin text-amber-600" />
                  {stage === "initiating"
                    ? "Preparing upload…"
                    : stage === "verifying"
                      ? "Verifying stored file…"
                      : `Uploading to ${targetLabel}…`}
                </span>
                <span>{progress}%</span>
              </div>
              <div
                role="progressbar"
                aria-valuenow={progress}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-label="Upload progress"
                className="h-2 w-full overflow-hidden rounded-full bg-stone-200"
              >
                <div
                  className="h-full rounded-full bg-amber-600 transition-all duration-150"
                  style={{ width: `${progress}%` }}
                />
              </div>
            </div>
          )}

          {!isBusy && (
            <div className="mt-4 flex justify-end">
              <button
                type="button"
                onClick={handleUpload}
                className="inline-flex items-center gap-2 rounded-xl bg-amber-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-amber-700 focus:outline-none focus:ring-2 focus:ring-amber-500/40"
              >
                <UploadCloud className="h-4 w-4" />
                Upload to Session
              </button>
            </div>
          )}
        </div>
      )}

      {stage === "success" && lastUploaded && (
        <div
          role="status"
          className="flex items-start gap-2.5 rounded-xl bg-emerald-50 p-3.5 text-sm text-emerald-800 ring-1 ring-emerald-200"
        >
          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
          <div>
            <p className="font-medium">Upload verified and saved</p>
            <p className="mt-0.5 text-xs text-emerald-700">
              {lastUploaded.file_name} ({formatFileSize(lastUploaded.file_size)}) stored via{" "}
              <strong>{lastUploaded.storage_type === "s3" ? "Amazon S3" : "Local Dev Storage"}</strong>.
            </p>
          </div>
        </div>
      )}

      {stage === "error" && error && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-xl bg-red-50 p-3.5 text-sm text-red-800 ring-1 ring-red-200"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-600" />
          <div>
            <p className="font-medium">Upload failed</p>
            <p className="mt-0.5 text-xs text-red-700">{error}</p>
          </div>
        </div>
      )}
    </div>
  );
}
