import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  Clock,
  Eye,
  FileText,
  Loader2,
  Scale,
} from "lucide-react";
import { api } from "../services/api";
import type { ObservationEvidenceResponse, VisualObservation } from "../types";
import { formatDuration, formatFrameTimestamp } from "../utils/media";

interface ObservationListProps {
  sessionId: string;
  observations: VisualObservation[];
}

type FilterMode = "all" | "gesture_measurement" | "readiness" | "uncertain";

export function ObservationList({ sessionId, observations }: ObservationListProps) {
  const [filter, setFilter] = useState<FilterMode>("all");
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [evidenceMap, setEvidenceMap] = useState<Record<string, ObservationEvidenceResponse>>({});
  const [evidenceErrors, setEvidenceErrors] = useState<Record<string, string>>({});
  const [frameUrls, setFrameUrls] = useState<Record<string, string>>({});
  const [loadingId, setLoadingId] = useState<string | null>(null);
  const activeSessionRef = useRef(sessionId);
  activeSessionRef.current = sessionId;

  useEffect(() => {
    setFilter("all");
    setExpandedId(null);
    setEvidenceMap({});
    setEvidenceErrors({});
    setFrameUrls({});
    setLoadingId(null);
  }, [sessionId]);

  const filtered = observations.filter((obs) => {
    if (filter === "gesture_measurement") return obs.category === "gesture_measurement";
    if (filter === "readiness") return obs.category !== "gesture_measurement";
    if (filter === "uncertain") {
      return Boolean(
        obs.metadata_json?.is_uncertain ||
          obs.metadata_json?.estimation_method === "unknown" ||
          obs.metadata_json?.estimation_method === "insufficient_evidence"
      );
    }
    return true;
  });

  async function toggleEvidence(obs: VisualObservation) {
    if (expandedId === obs.id) {
      setExpandedId(null);
      return;
    }
    setExpandedId(obs.id);
    if (evidenceMap[obs.id]) return;

    const requestSessionId = sessionId;
    setLoadingId(obs.id);
    setEvidenceErrors((prev) => {
      const next = { ...prev };
      delete next[obs.id];
      return next;
    });
    try {
      const ev = await api.getObservationEvidence(obs.id, requestSessionId);
      if (activeSessionRef.current !== requestSessionId) return;
      setEvidenceMap((prev) => ({ ...prev, [obs.id]: ev }));
      const framesToLoad = ev.supporting_frames.length > 0
        ? ev.supporting_frames
        : ev.primary_frame
          ? [ev.primary_frame]
          : [];
      const entries = await Promise.all(
        framesToLoad.map(async (f) => {
          try {
            const urlRes = await api.getFrameUrl(f.id, requestSessionId);
            return [f.id, urlRes.url] as const;
          } catch {
            return [f.id, ""] as const;
          }
        })
      );
      if (activeSessionRef.current !== requestSessionId) return;
      setFrameUrls((prev) => {
        const next = { ...prev };
        for (const [id, url] of entries) {
          if (url) next[id] = url;
        }
        return next;
      });
    } catch (err) {
      if (activeSessionRef.current !== requestSessionId) return;
      setEvidenceErrors((prev) => ({
        ...prev,
        [obs.id]:
          err instanceof Error ? err.message : "Could not load supporting evidence for this item.",
      }));
    } finally {
      if (activeSessionRef.current === requestSessionId) {
        setLoadingId(null);
      }
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter observations">
        {(
          [
            ["all", `All (${observations.length})`],
            ["gesture_measurement", "Gesture Estimates"],
            ["readiness", "Readiness Cues"],
            ["uncertain", "Uncertain Only"],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            onClick={() => setFilter(key)}
            className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
              filter === key
                ? "bg-stone-900 text-white"
                : "bg-stone-100 text-stone-600 hover:bg-stone-200 hover:text-stone-900"
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {filtered.length === 0 ? (
        <p className="rounded-xl border border-dashed border-stone-200 bg-stone-50 px-4 py-8 text-center text-sm text-stone-500">
          {observations.length === 0
            ? "No visual observations yet. Run Full Analysis with a configured Amazon Bedrock multimodal model to detect gesture estimates and cooking readiness cues."
            : "No observations match the selected filter."}
        </p>
      ) : (
        <ul className="space-y-3">
          {filtered.map((obs) => {
            const meta = obs.metadata_json || {};
            const isGesture = obs.category === "gesture_measurement";
            const ts = formatFrameTimestamp(obs.evidence_timestamp, obs.evidence_timestamp_source);
            const hasRange =
              meta.estimated_min !== null &&
              meta.estimated_min !== undefined &&
              meta.estimated_max !== null &&
              meta.estimated_max !== undefined;
            const isExpanded = expandedId === obs.id;
            const evidence = evidenceMap[obs.id];

            return (
              <li
                key={obs.id}
                className="rounded-xl border border-stone-200 bg-stone-50/60 p-4"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ${
                      isGesture
                        ? "bg-sky-50 text-sky-800 ring-sky-200"
                        : "bg-emerald-50 text-emerald-800 ring-emerald-200"
                    }`}
                  >
                    {isGesture ? <Scale className="h-3 w-3" /> : <Eye className="h-3 w-3" />}
                    {(obs.category || obs.observation_type).replace(/_/g, " ")}
                  </span>

                  <span
                    title={ts.tooltip}
                    className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 font-mono text-[11px] font-semibold ring-1 ${
                      ts.isEstimated
                        ? "bg-amber-50 text-amber-800 ring-amber-200"
                        : "bg-white text-stone-800 ring-stone-200"
                    }`}
                  >
                    <Clock className="h-3 w-3" />
                    {ts.label}
                  </span>

                  {obs.confidence !== null && (
                    <span className="text-[11px] font-medium text-stone-600">
                      Confidence: {Math.round(obs.confidence * 100)}%
                    </span>
                  )}

                  {meta.is_uncertain && (
                    <span className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-medium text-amber-900">
                      <AlertTriangle className="h-3 w-3" />
                      Uncertain
                    </span>
                  )}

                  {meta.conflicts_with_transcript && (
                    <span className="inline-flex items-center gap-1 rounded-full bg-red-100 px-2 py-0.5 text-[11px] font-medium text-red-800">
                      <AlertTriangle className="h-3 w-3" />
                      Conflicts with transcript
                    </span>
                  )}
                </div>

                <p className="mt-2 text-sm leading-relaxed text-stone-900">{obs.description}</p>

                {isGesture && (
                  <div className="mt-2.5 flex flex-wrap gap-x-5 gap-y-1 rounded-lg bg-white px-3 py-2 text-xs text-stone-600 ring-1 ring-stone-200/80">
                    <span>
                      Observed:{" "}
                      <strong className="text-stone-800">
                        {[meta.observed_utensil, meta.observed_action]
                          .filter(Boolean)
                          .join(" • ") || "Not clearly visible"}
                      </strong>
                    </span>
                    <span>
                      Estimate:{" "}
                      <strong className="text-stone-800">
                        {hasRange
                          ? `${meta.estimated_min}–${meta.estimated_max} ${meta.unit || ""}`.trim()
                          : "Unknown / insufficient evidence"}
                      </strong>
                    </span>
                    <span>
                      Method:{" "}
                      <strong className="text-stone-800">
                        {(meta.estimation_method || "unknown").replace(/_/g, " ")}
                      </strong>
                    </span>
                  </div>
                )}

                {meta.conflict_note && (
                  <p className="mt-2 text-xs text-red-700">
                    <strong>Conflict note:</strong> {meta.conflict_note}
                  </p>
                )}

                <div className="mt-3 flex items-center justify-between">
                  <span className="text-[11px] text-stone-500">
                    Supporting frames: {Math.max(1, obs.supporting_frame_ids.length)} • Source:{" "}
                    {obs.source}
                  </span>
                  <button
                    type="button"
                    onClick={() => void toggleEvidence(obs)}
                    className="inline-flex items-center gap-1 rounded-lg border border-stone-300 bg-white px-2.5 py-1 text-xs font-semibold text-stone-700 hover:bg-stone-50"
                  >
                    {loadingId === obs.id ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : isExpanded ? (
                      <ChevronUp className="h-3 w-3" />
                    ) : (
                      <ChevronDown className="h-3 w-3" />
                    )}
                    {isExpanded ? "Hide Evidence" : "View Evidence"}
                  </button>
                </div>

                {isExpanded && evidenceErrors[obs.id] && (
                  <div
                    role="alert"
                    className="mt-3 flex items-start gap-2 rounded-lg bg-red-50 p-3 text-xs text-red-800 ring-1 ring-red-200"
                  >
                    <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-red-600" />
                    <span>{evidenceErrors[obs.id]}</span>
                  </div>
                )}

                {isExpanded && evidence && (
                  <div className="mt-3 space-y-3 border-t border-stone-200 pt-3">
                    {evidence.linked_transcript_segment && (
                      <div className="rounded-lg bg-amber-50/70 p-2.5 text-xs text-stone-800 ring-1 ring-amber-200">
                        <p className="flex items-center gap-1 font-semibold text-amber-900">
                          <FileText className="h-3 w-3" />
                          Aligned Spoken Evidence (
                          {formatDuration(evidence.linked_transcript_segment.start_time)}–
                          {formatDuration(evidence.linked_transcript_segment.end_time)})
                        </p>
                        <p className="mt-1">"{evidence.linked_transcript_segment.text}"</p>
                      </div>
                    )}

                    <div className="grid gap-2 sm:grid-cols-3">
                      {(evidence.supporting_frames.length > 0
                        ? evidence.supporting_frames
                        : evidence.primary_frame
                          ? [evidence.primary_frame]
                          : []
                      ).map((f) => {
                        const fts = formatFrameTimestamp(
                          f.timestamp,
                          f.timestamp_source,
                          f.frame_index
                        );
                        return (
                          <div
                            key={f.id}
                            className="overflow-hidden rounded-lg border border-stone-200 bg-white"
                          >
                            {frameUrls[f.id] && (
                              <img
                                src={frameUrls[f.id]}
                                alt={`Supporting frame at ${fts.label}`}
                                className="aspect-video w-full object-cover"
                              />
                            )}
                            <p className="px-2 py-1 font-mono text-[10px] text-stone-600">
                              {fts.label}
                            </p>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
