import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  FileText,
  Info,
  Loader2,
  Play,
  RefreshCw,
  User,
} from "lucide-react";
import { api } from "../services/api";
import type {
  ConfigReadinessResponse,
  MediaAsset,
  TranscriptSegment,
  TranscriptionJob,
} from "../types";
import { formatDuration } from "../utils/media";

interface TranscriptPanelProps {
  sessionId: string;
  config: ConfigReadinessResponse | null;
  mediaAssets: MediaAsset[];
  jobs: TranscriptionJob[];
  segments: TranscriptSegment[];
  audioNoteMediaIds: Set<string>;
  onUpdated: () => Promise<void>;
}

const LANGUAGE_CHOICES = [
  { value: "en-IN", label: "Indian English (en-IN)" },
  { value: "hi-IN", label: "Hindi (hi-IN)" },
  { value: "en-US", label: "US English (en-US)" },
  { value: "auto", label: "Auto-detect (English / Hindi)" },
];

export function TranscriptPanel({
  sessionId,
  config,
  mediaAssets,
  jobs,
  segments,
  audioNoteMediaIds,
  onUpdated,
}: TranscriptPanelProps) {
  const [selectedLang, setSelectedLang] = useState(
    config?.identify_language ? "auto" : config?.transcribe_language_code || "en-IN"
  );
  const [startingMediaId, setStartingMediaId] = useState<string | null>(null);
  const [refreshingJobId, setRefreshingJobId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const mountedRef = useRef(true);
  const activeSessionRef = useRef(sessionId);
  activeSessionRef.current = sessionId;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const originalMedia = mediaAssets.filter(
    (m) => m.upload_status === "uploaded" && !audioNoteMediaIds.has(m.id)
  );
  const originalJobs = jobs.filter((j) => j.source_type === "original_media");
  const originalSegments = segments.filter(
    (s) => s.source === "original_media" || s.source === "transcribe"
  );

  const transcribeReady = Boolean(config?.transcribe_ready);

  function latestJobForMedia(mediaId: string): TranscriptionJob | undefined {
    return originalJobs.find((j) => j.media_asset_id === mediaId);
  }

  async function handleStart(media: MediaAsset) {
    const requestSessionId = sessionId;
    setError(null);
    setNotice(null);
    setStartingMediaId(media.id);
    try {
      const isAuto = selectedLang === "auto";
      const job = await api.startTranscription(requestSessionId, media.id, {
        source_type: "original_media",
        identify_language: isAuto,
        language_code: isAuto ? undefined : selectedLang,
      });
      if (!mountedRef.current || activeSessionRef.current !== requestSessionId) return;
      setNotice(`Transcription job queued (${job.job_name}). Use Refresh Status to check progress.`);
      await onUpdated();
    } catch (err) {
      if (!mountedRef.current || activeSessionRef.current !== requestSessionId) return;
      setError(err instanceof Error ? err.message : "Could not start transcription.");
    } finally {
      if (mountedRef.current && activeSessionRef.current === requestSessionId) {
        setStartingMediaId(null);
      }
    }
  }

  async function handleRefresh(job: TranscriptionJob) {
    const requestSessionId = sessionId;
    setError(null);
    setNotice(null);
    setRefreshingJobId(job.id);
    try {
      const updated = await api.refreshTranscriptionJob(job.id, requestSessionId);
      if (!mountedRef.current || activeSessionRef.current !== requestSessionId) return;
      if (updated.status === "completed") {
        setNotice("Transcription completed and verbatim timestamped segments are saved.");
      } else if (updated.status === "failed") {
        setError(updated.error_message || "Amazon Transcribe reported that this job failed.");
      } else {
        setNotice(`Job is currently ${updated.status.replace("_", " ")}.`);
      }
      await onUpdated();
    } catch (err) {
      if (!mountedRef.current || activeSessionRef.current !== requestSessionId) return;
      setError(err instanceof Error ? err.message : "Could not refresh transcription status.");
    } finally {
      if (mountedRef.current && activeSessionRef.current === requestSessionId) {
        setRefreshingJobId(null);
      }
    }
  }

  return (
    <div className="space-y-6">
      {/* Honesty banner when AWS Transcribe isn't available */}
      {!transcribeReady && (
        <div
          role="note"
          className="flex items-start gap-3 rounded-2xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900"
        >
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
          <div className="space-y-1">
            <p className="font-semibold">Amazon Transcribe is not configured in this environment</p>
            <p className="text-xs leading-relaxed text-amber-800">
              No fake transcripts are generated in local mode. To transcribe real audio/video, set{" "}
              <code>STORAGE_MODE=s3</code>, <code>S3_BUCKET_NAME</code>, and AWS credentials in{" "}
              <code>backend/.env</code>. You can still add typed and recorded user notes in the{" "}
              <strong>Notes &amp; Context</strong> tab.
            </p>
          </div>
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

      {/* Original Cooking Media & Job Controls */}
      <section className="rounded-2xl border border-stone-200 bg-white p-6 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-stone-900">
              Original Cooking Recording Transcription
            </h2>
            <p className="text-xs text-stone-500">
              Converted asynchronously via Amazon Transcribe. Preserved separately from user notes.
            </p>
          </div>

          <div className="flex items-center gap-2">
            <label htmlFor="tx-lang-select" className="text-xs font-medium text-stone-600">
              Language:
            </label>
            <select
              id="tx-lang-select"
              value={selectedLang}
              onChange={(e) => setSelectedLang(e.target.value)}
              className="rounded-lg border border-stone-300 bg-stone-50 px-2.5 py-1.5 text-xs font-medium text-stone-800 focus:border-amber-500 focus:outline-none focus:ring-2 focus:ring-amber-500/20"
            >
              {LANGUAGE_CHOICES.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>
        </div>

        {originalMedia.length === 0 ? (
          <p className="mt-4 rounded-xl border border-dashed border-stone-200 bg-stone-50 px-4 py-6 text-center text-sm text-stone-500">
            Upload or record a cooking audio/video in the <strong>Capture Media</strong> tab first.
          </p>
        ) : (
          <ul className="mt-4 divide-y divide-stone-200 rounded-xl border border-stone-200">
            {originalMedia.map((media) => {
              const job = latestJobForMedia(media.id);
              const isS3 = media.storage_type === "s3";
              const isActiveJob = job?.status === "queued" || job?.status === "in_progress";
              const canStart = isS3 && transcribeReady && !isActiveJob && job?.status !== "completed";

              return (
                <li
                  key={media.id}
                  className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between"
                >
                  <div className="min-w-0 space-y-1">
                    <p className="truncate text-sm font-medium text-stone-900">{media.file_name}</p>
                    <div className="flex flex-wrap items-center gap-2 text-xs text-stone-500">
                      <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800 ring-1 ring-amber-200">
                        Source: Original Recording
                      </span>
                      <span>{isS3 ? "Amazon S3" : "Local Dev (cannot transcribe)"}</span>
                      {job && <JobStatusBadge status={job.status} />}
                      {job?.detected_language && (
                        <span className="text-stone-600">Lang: {job.detected_language}</span>
                      )}
                    </div>
                    {job?.status === "failed" && job.error_message && (
                      <p className="text-xs text-red-700">{job.error_message}</p>
                    )}
                  </div>

                  <div className="flex shrink-0 flex-wrap items-center gap-2">
                    {isActiveJob && job && (
                      <button
                        type="button"
                        disabled={refreshingJobId === job.id}
                        onClick={() => void handleRefresh(job)}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-stone-300 bg-white px-3 py-1.5 text-xs font-semibold text-stone-800 hover:bg-stone-50 disabled:opacity-50"
                      >
                        {refreshingJobId === job.id ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <RefreshCw className="h-3.5 w-3.5" />
                        )}
                        Refresh Status
                      </button>
                    )}

                    {canStart && (
                      <button
                        type="button"
                        disabled={startingMediaId === media.id}
                        onClick={() => void handleStart(media)}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-amber-700 disabled:opacity-50"
                      >
                        {startingMediaId === media.id ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Play className="h-3.5 w-3.5" />
                        )}
                        Start Transcription
                      </button>
                    )}

                    {!job && (!isS3 || !transcribeReady) && (
                      <button
                        type="button"
                        disabled
                        className="inline-flex cursor-not-allowed items-center gap-1.5 rounded-lg bg-stone-100 px-3 py-1.5 text-xs font-medium text-stone-400"
                      >
                        Requires S3 &amp; AWS
                      </button>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      {/* Verbatim Timestamped Transcript Segments */}
      <section className="rounded-2xl border border-stone-200 bg-white p-6 shadow-xs">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <FileText className="h-4 w-4 text-amber-600" />
            <h2 className="text-base font-semibold text-stone-900">
              Timestamped Original Transcript
            </h2>
          </div>
          <span className="rounded-full bg-stone-100 px-2.5 py-0.5 text-xs font-medium text-stone-600">
            {originalSegments.length} {originalSegments.length === 1 ? "segment" : "segments"}
          </span>
        </div>

        {originalSegments.length === 0 ? (
          <p className="mt-4 rounded-xl border border-dashed border-stone-200 bg-stone-50 px-4 py-8 text-center text-sm text-stone-500">
            No original transcript segments yet. Once Amazon Transcribe finishes a job and you
            refresh its status, verbatim timestamped segments will appear here.
          </p>
        ) : (
          <ol className="mt-4 space-y-3">
            {originalSegments.map((seg) => (
              <li
                key={seg.id}
                className="rounded-xl border border-stone-200 bg-stone-50/70 p-3.5"
              >
                <div className="flex flex-wrap items-center gap-2 text-xs text-stone-500">
                  <span className="inline-flex items-center gap-1 rounded-md bg-white px-2 py-0.5 font-mono font-semibold text-stone-800 ring-1 ring-stone-200">
                    <Clock className="h-3 w-3 text-amber-600" />
                    {formatDuration(seg.start_time)} – {formatDuration(seg.end_time)}
                  </span>
                  {seg.speaker && (
                    <span className="inline-flex items-center gap-1 rounded-full bg-stone-200/70 px-2 py-0.5 font-medium text-stone-700">
                      <User className="h-3 w-3" />
                      {seg.speaker}
                    </span>
                  )}
                  {seg.language && <span>{seg.language}</span>}
                  {seg.confidence !== null && (
                    <span>Confidence: {Math.round(seg.confidence * 100)}%</span>
                  )}
                  <span className="ml-auto rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800 ring-1 ring-amber-200">
                    Original Transcript
                  </span>
                </div>
                <p className="mt-2 text-sm leading-relaxed text-stone-900">{seg.text}</p>
              </li>
            ))}
          </ol>
        )}
      </section>
    </div>
  );
}

function JobStatusBadge({ status }: { status: string }) {
  const styles =
    status === "completed"
      ? "bg-emerald-50 text-emerald-700 ring-emerald-200"
      : status === "failed"
        ? "bg-red-50 text-red-700 ring-red-200"
        : status === "in_progress"
          ? "bg-sky-50 text-sky-700 ring-sky-200"
          : "bg-stone-100 text-stone-700 ring-stone-200";
  return (
    <span className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium capitalize ring-1 ${styles}`}>
      {status.replace("_", " ")}
    </span>
  );
}
