import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Loader2,
  Mic,
  Pause,
  Play,
  RotateCcw,
  Square,
  UploadCloud,
  Video,
} from "lucide-react";
import { useMediaRecorder, type RecordingMode } from "../hooks/useMediaRecorder";
import { api } from "../services/api";
import type { MediaAsset, StorageMode } from "../types";
import { formatDuration, formatFileSize } from "../utils/media";

interface MediaRecorderPanelProps {
  sessionId: string;
  storageMode: StorageMode;
  onUploaded: (asset: MediaAsset) => void;
}

export function MediaRecorderPanel({
  sessionId,
  storageMode,
  onUploaded,
}: MediaRecorderPanelProps) {
  const [mode, setMode] = useState<RecordingMode>("audio");
  const [uploadStage, setUploadStage] = useState<
    "idle" | "initiating" | "uploading" | "verifying" | "success" | "error"
  >("idle");
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploadedAsset, setUploadedAsset] = useState<MediaAsset | null>(null);

  const liveVideoRef = useRef<HTMLVideoElement | null>(null);

  const recorder = useMediaRecorder(mode);

  useEffect(() => {
    if (liveVideoRef.current) {
      liveVideoRef.current.srcObject = recorder.liveStream;
    }
  }, [recorder.liveStream]);

  const isUploading =
    uploadStage === "initiating" || uploadStage === "uploading" || uploadStage === "verifying";
  const isActive = recorder.status === "recording" || recorder.status === "paused";
  const targetLabel = storageMode === "s3" ? "Amazon S3 (private)" : "Local Dev Storage";

  function handleModeSwitch(nextMode: RecordingMode) {
    if (isActive || isUploading) return;
    setUploadStage("idle");
    setUploadError(null);
    setUploadedAsset(null);
    setMode(nextMode);
  }

  function handleRetake() {
    setUploadStage("idle");
    setUploadProgress(0);
    setUploadError(null);
    setUploadedAsset(null);
    recorder.reset();
  }

  async function handleUploadRecording() {
    const file = recorder.buildFile();
    if (!file || isUploading) return;
    setUploadError(null);
    setUploadedAsset(null);
    try {
      const asset = await api.uploadSessionMedia(sessionId, file, (pct, stage) => {
        setUploadProgress(pct);
        setUploadStage(stage);
      });
      setUploadStage("success");
      setUploadedAsset(asset);
      onUploaded(asset);
    } catch (err) {
      setUploadStage("error");
      setUploadError(err instanceof Error ? err.message : "Could not upload recording.");
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div
          role="group"
          aria-label="Recording mode"
          className="inline-flex rounded-xl bg-stone-100 p-1"
        >
          <button
            type="button"
            disabled={isActive || isUploading}
            onClick={() => handleModeSwitch("audio")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
              mode === "audio"
                ? "bg-white text-stone-900 shadow-xs"
                : "text-stone-600 hover:text-stone-900"
            } disabled:opacity-50`}
          >
            <Mic className="h-3.5 w-3.5" />
            Audio Only
          </button>
          <button
            type="button"
            disabled={isActive || isUploading}
            onClick={() => handleModeSwitch("video")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
              mode === "video"
                ? "bg-white text-stone-900 shadow-xs"
                : "text-stone-600 hover:text-stone-900"
            } disabled:opacity-50`}
          >
            <Video className="h-3.5 w-3.5" />
            Video + Audio
          </button>
        </div>

        <div className="flex items-center gap-2">
          <span
            className={`h-2.5 w-2.5 rounded-full ${
              recorder.status === "recording"
                ? "animate-pulse bg-red-500"
                : recorder.status === "paused"
                  ? "bg-amber-500"
                  : "bg-stone-300"
            }`}
            aria-hidden="true"
          />
          <span
            aria-live="polite"
            className="font-mono text-sm font-semibold tabular-nums text-stone-800"
          >
            {formatDuration(recorder.elapsedSec)}
          </span>
          <span className="text-xs capitalize text-stone-500">{recorder.status}</span>
        </div>
      </div>

      {/* Live camera preview while recording video */}
      {mode === "video" && isActive && (
        <div className="overflow-hidden rounded-2xl border border-stone-200 bg-stone-900">
          <video
            ref={liveVideoRef}
            autoPlay
            muted
            playsInline
            className="aspect-video w-full object-cover"
          />
        </div>
      )}

      {/* Recorded media preview */}
      {recorder.status === "stopped" && recorder.previewUrl && (
        <div className="space-y-3 rounded-2xl border border-stone-200 bg-stone-50 p-4">
          <div className="flex items-center justify-between text-xs text-stone-600">
            <span className="font-semibold text-stone-800">Recording Preview</span>
            <span>
              {recorder.mimeType || "Recorded media"} •{" "}
              {formatFileSize(recorder.recordedBlob?.size)}
            </span>
          </div>
          {mode === "video" ? (
            <video
              src={recorder.previewUrl}
              controls
              className="aspect-video w-full rounded-xl bg-black"
            />
          ) : (
            <audio src={recorder.previewUrl} controls className="w-full" />
          )}

          {isUploading && (
            <div className="space-y-1.5">
              <div className="flex items-center justify-between text-xs font-medium text-stone-600">
                <span className="flex items-center gap-1.5">
                  <Loader2 className="h-3.5 w-3.5 animate-spin text-amber-600" />
                  {uploadStage === "initiating"
                    ? "Preparing upload…"
                    : uploadStage === "verifying"
                      ? "Verifying stored file…"
                      : `Uploading to ${targetLabel}…`}
                </span>
                <span>{uploadProgress}%</span>
              </div>
              <div
                role="progressbar"
                aria-valuenow={uploadProgress}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-label="Recording upload progress"
                className="h-2 w-full overflow-hidden rounded-full bg-stone-200"
              >
                <div
                  className="h-full rounded-full bg-amber-600 transition-all duration-150"
                  style={{ width: `${uploadProgress}%` }}
                />
              </div>
            </div>
          )}
        </div>
      )}

      {/* Recorder Controls */}
      <div className="flex flex-wrap items-center gap-2.5">
        {(recorder.status === "idle" || recorder.status === "error") && (
          <button
            type="button"
            onClick={() => {
              setUploadStage("idle");
              setUploadError(null);
              void recorder.start();
            }}
            className="inline-flex items-center gap-2 rounded-xl bg-red-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-red-700 focus:outline-none focus:ring-2 focus:ring-red-500/40"
          >
            {mode === "audio" ? <Mic className="h-4 w-4" /> : <Video className="h-4 w-4" />}
            Start Recording
          </button>
        )}

        {recorder.status === "requesting" && (
          <button
            type="button"
            disabled
            className="inline-flex items-center gap-2 rounded-xl bg-stone-200 px-4 py-2.5 text-sm font-semibold text-stone-600"
          >
            <Loader2 className="h-4 w-4 animate-spin" />
            Requesting permissions…
          </button>
        )}

        {recorder.status === "recording" && (
          <>
            {recorder.canPause && (
              <button
                type="button"
                onClick={recorder.pause}
                className="inline-flex items-center gap-2 rounded-xl border border-stone-300 bg-white px-4 py-2.5 text-sm font-semibold text-stone-800 hover:bg-stone-50"
              >
                <Pause className="h-4 w-4" />
                Pause
              </button>
            )}
            <button
              type="button"
              onClick={recorder.stop}
              className="inline-flex items-center gap-2 rounded-xl bg-stone-900 px-4 py-2.5 text-sm font-semibold text-white hover:bg-stone-800"
            >
              <Square className="h-4 w-4" />
              Stop
            </button>
          </>
        )}

        {recorder.status === "paused" && (
          <>
            {recorder.canPause && (
              <button
                type="button"
                onClick={recorder.resume}
                className="inline-flex items-center gap-2 rounded-xl bg-amber-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-amber-700"
              >
                <Play className="h-4 w-4" />
                Resume
              </button>
            )}
            <button
              type="button"
              onClick={recorder.stop}
              className="inline-flex items-center gap-2 rounded-xl bg-stone-900 px-4 py-2.5 text-sm font-semibold text-white hover:bg-stone-800"
            >
              <Square className="h-4 w-4" />
              Stop
            </button>
          </>
        )}

        {recorder.status === "stopped" && (
          <>
            <button
              type="button"
              disabled={isUploading}
              onClick={handleRetake}
              className="inline-flex items-center gap-2 rounded-xl border border-stone-300 bg-white px-4 py-2.5 text-sm font-semibold text-stone-800 hover:bg-stone-50 disabled:opacity-50"
            >
              <RotateCcw className="h-4 w-4" />
              Retake
            </button>
            <button
              type="button"
              disabled={isUploading || uploadStage === "success"}
              onClick={handleUploadRecording}
              className="inline-flex items-center gap-2 rounded-xl bg-amber-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-amber-700 focus:outline-none focus:ring-2 focus:ring-amber-500/40 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <UploadCloud className="h-4 w-4" />
              {uploadStage === "success" ? "Uploaded" : `Upload to ${targetLabel}`}
            </button>
          </>
        )}
      </div>

      {recorder.error && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-xl bg-red-50 p-3.5 text-sm text-red-800 ring-1 ring-red-200"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-600" />
          <div>
            <p className="font-medium">Recording unavailable</p>
            <p className="mt-0.5 text-xs text-red-700">{recorder.error}</p>
          </div>
        </div>
      )}

      {uploadStage === "success" && uploadedAsset && (
        <div
          role="status"
          className="flex items-start gap-2.5 rounded-xl bg-emerald-50 p-3.5 text-sm text-emerald-800 ring-1 ring-emerald-200"
        >
          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
          <div>
            <p className="font-medium">Recording verified and saved</p>
            <p className="mt-0.5 text-xs text-emerald-700">
              {uploadedAsset.file_name} ({formatFileSize(uploadedAsset.file_size)}) stored via{" "}
              <strong>{uploadedAsset.storage_type === "s3" ? "Amazon S3" : "Local Dev Storage"}</strong>.
            </p>
          </div>
        </div>
      )}

      {uploadStage === "error" && uploadError && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-xl bg-red-50 p-3.5 text-sm text-red-800 ring-1 ring-red-200"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-600" />
          <div>
            <p className="font-medium">Recording upload failed</p>
            <p className="mt-0.5 text-xs text-red-700">{uploadError}</p>
          </div>
        </div>
      )}
    </div>
  );
}
