import { useEffect, useState } from "react";
import { Clock, Image as ImageIcon, Loader2, X } from "lucide-react";
import { api } from "../services/api";
import type { VideoFrame } from "../types";
import { formatFrameTimestamp } from "../utils/media";

interface FrameGalleryProps {
  sessionId: string;
  frames: VideoFrame[];
  onSelectFrame?: (frame: VideoFrame) => void;
}

export function FrameGallery({ sessionId, frames, onSelectFrame }: FrameGalleryProps) {
  const [urls, setUrls] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(false);
  const [activeModal, setActiveModal] = useState<VideoFrame | null>(null);

  useEffect(() => {
    setActiveModal(null);
    setUrls({});
  }, [sessionId]);

  useEffect(() => {
    let active = true;
    async function loadUrls() {
      if (frames.length === 0) {
        setUrls({});
        return;
      }
      setLoading(true);
      try {
        const entries = await Promise.all(
          frames.map(async (f) => {
            try {
              const res = await api.getFrameUrl(f.id, sessionId);
              return [f.id, res.url] as const;
            } catch {
              return [f.id, ""] as const;
            }
          })
        );
        if (active) {
          const map: Record<string, string> = {};
          for (const [id, url] of entries) {
            if (url) map[id] = url;
          }
          setUrls(map);
        }
      } finally {
        if (active) setLoading(false);
      }
    }
    void loadUrls();
    return () => {
      active = false;
    };
  }, [frames, sessionId]);

  if (frames.length === 0) {
    return (
      <p className="rounded-xl border border-dashed border-stone-200 bg-stone-50 px-4 py-8 text-center text-sm text-stone-500">
        No extracted frames yet. Select an uploaded video above and click{" "}
        <strong>Extract Frames</strong> or <strong>Run Full Analysis</strong>.
      </p>
    );
  }

  return (
    <div className="space-y-3">
      {loading && (
        <div className="flex items-center gap-2 text-xs text-stone-500">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          Loading frame previews…
        </div>
      )}

      <div className="grid gap-3 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4">
        {frames.map((frame) => {
          const ts = formatFrameTimestamp(frame.timestamp, frame.timestamp_source, frame.frame_index);
          const imgUrl = urls[frame.id];

          return (
            <button
              key={frame.id}
              type="button"
              onClick={() => {
                setActiveModal(frame);
                onSelectFrame?.(frame);
              }}
              className="group overflow-hidden rounded-xl border border-stone-200 bg-white text-left shadow-xs transition hover:border-amber-400 focus:outline-none focus:ring-2 focus:ring-amber-500/30"
            >
              <div className="relative aspect-video bg-stone-100">
                {imgUrl ? (
                  <img
                    src={imgUrl}
                    alt={`Extracted frame at ${ts.label}`}
                    className="h-full w-full object-cover"
                    loading="lazy"
                  />
                ) : (
                  <div className="flex h-full w-full items-center justify-center text-stone-400">
                    <ImageIcon className="h-5 w-5" />
                  </div>
                )}
                <span
                  title={ts.tooltip}
                  className={`absolute bottom-1.5 left-1.5 inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 font-mono text-[11px] font-semibold backdrop-blur-xs ${
                    ts.isEstimated
                      ? "bg-amber-900/80 text-amber-100"
                      : "bg-stone-900/75 text-white"
                  }`}
                >
                  <Clock className="h-3 w-3" />
                  {ts.label}
                </span>
              </div>

              <div className="flex items-center justify-between gap-2 px-2.5 py-2 text-[11px] text-stone-500">
                <span className="truncate capitalize">
                  {(frame.selection_reason || "interval").replace(/_/g, " ")}
                </span>
                <span className="shrink-0 capitalize">
                  {frame.storage_type === "s3" ? "S3" : "Local"}
                </span>
              </div>
            </button>
          );
        })}
      </div>

      {activeModal && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Inspect extracted video frame"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
          onClick={() => setActiveModal(null)}
        >
          <div
            className="w-full max-w-2xl overflow-hidden rounded-2xl bg-white shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-stone-200 px-5 py-3">
              <div>
                <p className="text-sm font-semibold text-stone-900">
                  {
                    formatFrameTimestamp(
                      activeModal.timestamp,
                      activeModal.timestamp_source,
                      activeModal.frame_index
                    ).label
                  }
                </p>
                <p className="text-xs text-stone-500">
                  {
                    formatFrameTimestamp(
                      activeModal.timestamp,
                      activeModal.timestamp_source,
                      activeModal.frame_index
                    ).tooltip
                  }
                </p>
              </div>
              <button
                type="button"
                onClick={() => setActiveModal(null)}
                aria-label="Close frame preview"
                className="rounded-lg p-1.5 text-stone-500 hover:bg-stone-100"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="bg-black">
              {urls[activeModal.id] && (
                <img
                  src={urls[activeModal.id]}
                  alt="Selected extracted frame"
                  className="max-h-[60vh] w-full object-contain"
                />
              )}
            </div>
            <div className="grid grid-cols-2 gap-2 px-5 py-3 text-xs text-stone-600 sm:grid-cols-4">
              <div>
                <span className="text-stone-400">Index</span>
                <p className="font-medium text-stone-800">#{activeModal.frame_index}</p>
              </div>
              <div>
                <span className="text-stone-400">Resolution</span>
                <p className="font-medium text-stone-800">
                  {activeModal.width && activeModal.height
                    ? `${activeModal.width}×${activeModal.height}`
                    : "—"}
                </p>
              </div>
              <div>
                <span className="text-stone-400">Sharpness</span>
                <p className="font-medium text-stone-800">
                  {activeModal.blur_score !== null ? activeModal.blur_score.toFixed(1) : "—"}
                </p>
              </div>
              <div>
                <span className="text-stone-400">Source</span>
                <p className="font-medium text-stone-800">
                  {activeModal.timestamp_source.replace(/_/g, " ")}
                </p>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
