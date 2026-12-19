import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Eye,
  Film,
  Info,
  Loader2,
  RefreshCw,
  RotateCcw,
} from "lucide-react";
import { api } from "../services/api";
import type {
  ConfigReadinessResponse,
  MediaAsset,
  VideoAnalysisJob,
  VideoFrame,
  VisualObservation,
} from "../types";
import { FrameGallery } from "./FrameGallery";
import { ObservationList } from "./ObservationList";

interface VideoAnalysisPanelProps {
  sessionId: string;
  config: ConfigReadinessResponse | null;
  mediaAssets: MediaAsset[];
  audioNoteMediaIds: Set<string>;
  onUpdated: () => Promise<void>;
}

const ACTIVE_STATUSES = new Set(["queued", "extracting_frames", "analyzing"]);

export function VideoAnalysisPanel({
  sessionId,
  config,
  mediaAssets,
  audioNoteMediaIds,
  onUpdated,
}: VideoAnalysisPanelProps) {
  const [jobs, setJobs] = useState<VideoAnalysisJob[]>([]);
  const [frames, setFrames] = useState<VideoFrame[]>([]);
  const [observations, setObservations] = useState<VisualObservation[]>([]);
  const [loading, setLoading] = useState(true);
  const [startingId, setStartingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const activeSessionRef = useRef(sessionId);
  activeSessionRef.current = sessionId;

  const videos = mediaAssets.filter(
    (m) =>
      m.upload_status === "uploaded" &&
      m.file_type.toLowerCase().startsWith("video/") &&
      !audioNoteMediaIds.has(m.id)
  );
  const bedrockReady = Boolean(config?.bedrock_ready);
  const opencvReady = config?.opencv_available !== false;
  const hasActiveJob = jobs.some((j) => ACTIVE_STATUSES.has(j.status));

  const loadAll = useCallback(async (targetSessionId: string, isActive?: () => boolean) => {
    const stillValid = () =>
      activeSessionRef.current === targetSessionId && (isActive ? isActive() : true);
    try {
      const [jobList, frameList, obsList] = await Promise.all([
        api.listAnalysisJobs(targetSessionId),
        api.listSessionFrames(targetSessionId),
        api.listObservations(targetSessionId),
      ]);
      if (!stillValid()) return;
      setJobs(jobList);
      setFrames(frameList);
      setObservations(obsList);
    } catch (err) {
      if (!stillValid()) return;
      setError(err instanceof Error ? err.message : "Could not load video analysis data.");
    } finally {
      if (stillValid()) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    setNotice(null);
    setJobs([]);
    setFrames([]);
    setObservations([]);
    void loadAll(sessionId, () => active);
    return () => {
      active = false;
    };
  }, [sessionId, loadAll]);

  useEffect(() => {
    if (!hasActiveJob) return;
    let active = true;
    const timer = window.setInterval(() => {
      void loadAll(sessionId, () => active).then(() => {
        if (active && activeSessionRef.current === sessionId) {
          void onUpdated();
        }
      });
    }, 2500);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [hasActiveJob, sessionId, loadAll, onUpdated]);

  function latestJobForMedia(mediaId: string): VideoAnalysisJob | undefined {
    return jobs.find((j) => j.media_asset_id === mediaId);
  }

  async function handleStart(
    media: MediaAsset,
    mode: "frames_only" | "full_analysis",
    forceRestart = false,
    existingJob?: VideoAnalysisJob
  ) {
    if (
      mode === "frames_only" &&
      existingJob?.status === "completed" &&
      existingJob.mode === "full_analysis"
    ) {
      const confirmed = window.confirm(
        "This video already has a completed Full Analysis with visual observations. " +
          "Re-extracting frames only will replace it and remove those observations once complete. " +
          "Continue?"
      );
      if (!confirmed) {
        return;
      }
    }

    const requestSessionId = sessionId;
    setError(null);
    setNotice(null);
    setStartingId(media.id);
    try {
      const job = await api.startVideoAnalysis(requestSessionId, media.id, {
        mode,
        force_restart: forceRestart,
      });
      if (activeSessionRef.current !== requestSessionId) return;
      setNotice(
        `Started ${mode === "frames_only" ? "frame extraction" : "full Bedrock analysis"} job (${job.status}).`
      );
      await loadAll(requestSessionId);
      await onUpdated();
    } catch (err) {
      if (activeSessionRef.current !== requestSessionId) return;
      setError(err instanceof Error ? err.message : "Could not start video analysis.");
    } finally {
      if (activeSessionRef.current === requestSessionId) {
        setStartingId(null);
      }
    }
  }

  return (
    <div className="space-y-6">
      {!bedrockReady && (
        <div
          role="note"
          className="flex items-start gap-3 rounded-2xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900"
        >
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
          <div className="space-y-1">
            <p className="font-semibold">Amazon Bedrock visual analysis is not configured</p>
            <p className="text-xs leading-relaxed text-amber-800">
              No fake visual observations are generated. You can still run{" "}
              <strong>Extract Frames</strong> locally with OpenCV. For full Gesture-to-Measurement
              and Cooking Readiness detection, set <code>BEDROCK_MODEL_ID</code> and AWS credentials
              in <code>backend/.env</code>.
            </p>
          </div>
        </div>
      )}

      {!opencvReady && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-xl bg-red-50 p-3.5 text-sm text-red-800 ring-1 ring-red-200"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>OpenCV is not available in the backend environment; frame extraction is disabled.</span>
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-xl bg-red-50 p-3.5 text-sm text-red-800 ring-1 ring-red-200"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {notice && (
        <div
          role="status"
          className="flex items-start gap-2.5 rounded-xl bg-emerald-50 p-3.5 text-sm text-emerald-800 ring-1 ring-emerald-200"
        >
          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{notice}</span>
        </div>
      )}

      <section className="rounded-2xl border border-stone-200 bg-white p-6 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-stone-900">Video Analysis Jobs</h2>
            <p className="text-xs text-stone-500">
              Extract timestamped key frames (local or S3) and analyze cooking gestures &amp;
              readiness cues via Amazon Bedrock.
            </p>
          </div>
          <button
            type="button"
            onClick={() => void loadAll(sessionId).then(() => onUpdated())}
            className="inline-flex items-center gap-1.5 rounded-lg border border-stone-300 bg-white px-3 py-1.5 text-xs font-semibold text-stone-700 hover:bg-stone-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${hasActiveJob ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </div>

        {loading ? (
          <div className="flex items-center gap-2 py-6 text-sm text-stone-500">
            <Loader2 className="h-4 w-4 animate-spin" />
            Loading video jobs…
          </div>
        ) : videos.length === 0 ? (
          <p className="mt-4 rounded-xl border border-dashed border-stone-200 bg-stone-50 px-4 py-6 text-center text-sm text-stone-500">
            Upload or record a cooking video (MP4/WebM) in <strong>Capture Media</strong> first.
          </p>
        ) : (
          <ul className="mt-4 divide-y divide-stone-200 rounded-xl border border-stone-200">
            {videos.map((video) => {
              const job = latestJobForMedia(video.id);
              const isActive = Boolean(job && ACTIVE_STATUSES.has(job.status));
              const isCompleted = job?.status === "completed";
              const busy = startingId === video.id;

              return (
                <li
                  key={video.id}
                  className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between"
                >
                  <div className="min-w-0 space-y-1">
                    <p className="flex items-center gap-2 truncate text-sm font-medium text-stone-900">
                      <Film className="h-4 w-4 shrink-0 text-amber-600" />
                      {video.file_name}
                    </p>
                    <div className="flex flex-wrap items-center gap-2 text-xs text-stone-500">
                      <span>{video.storage_type === "s3" ? "Amazon S3" : "Local Dev Storage"}</span>
                      {job && <JobBadge status={job.status} />}
                      {job && (
                        <span>
                          Frames: {job.frames_extracted} • Observations: {job.observations_created}
                        </span>
                      )}
                      {job?.mode && <span>Mode: {job.mode.replace("_", " ")}</span>}
                    </div>
                    {job?.status === "failed" && job.error_message && (
                      <p className="text-xs text-red-700">{job.error_message}</p>
                    )}
                  </div>

                  <div className="flex shrink-0 flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={busy || isActive || !opencvReady}
                      onClick={() => void handleStart(video, "frames_only", isCompleted, job)}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-stone-300 bg-white px-3 py-1.5 text-xs font-semibold text-stone-800 hover:bg-stone-50 disabled:opacity-50"
                    >
                      {isCompleted ? <RotateCcw className="h-3.5 w-3.5" /> : <Film className="h-3.5 w-3.5" />}
                      {isCompleted ? "Re-extract Frames" : "Extract Frames"}
                    </button>

                    <button
                      type="button"
                      disabled={busy || isActive || !opencvReady || !bedrockReady}
                      onClick={() => void handleStart(video, "full_analysis", isCompleted, job)}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-amber-700 disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      {busy || isActive ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Eye className="h-3.5 w-3.5" />
                      )}
                      {isCompleted ? "Re-run Full Analysis" : "Run Full Analysis"}
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section className="space-y-4 rounded-2xl border border-stone-200 bg-white p-6 shadow-xs">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-stone-900">Extracted Key Frames</h2>
          <span className="rounded-full bg-stone-100 px-2.5 py-0.5 text-xs font-medium text-stone-600">
            {frames.length} {frames.length === 1 ? "frame" : "frames"}
          </span>
        </div>
        <FrameGallery key={sessionId} sessionId={sessionId} frames={frames} />
      </section>

      <section className="space-y-4 rounded-2xl border border-stone-200 bg-white p-6 shadow-xs">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-stone-900">
            Visual Observations &amp; Gesture Estimates
          </h2>
          <span className="rounded-full bg-stone-100 px-2.5 py-0.5 text-xs font-medium text-stone-600">
            {observations.length} {observations.length === 1 ? "item" : "items"}
          </span>
        </div>
        <ObservationList key={sessionId} sessionId={sessionId} observations={observations} />
      </section>
    </div>
  );
}

function JobBadge({ status }: { status: string }) {
  const styles =
    status === "completed"
      ? "bg-emerald-50 text-emerald-700 ring-emerald-200"
      : status === "failed"
        ? "bg-red-50 text-red-700 ring-red-200"
        : "bg-sky-50 text-sky-700 ring-sky-200";
  return (
    <span className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium capitalize ring-1 ${styles}`}>
      {status.replace(/_/g, " ")}
    </span>
  );
}
