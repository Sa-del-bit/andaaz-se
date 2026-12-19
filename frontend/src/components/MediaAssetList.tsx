import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  Cloud,
  FileAudio,
  FileVideo,
  HardDrive,
  Loader2,
  Play,
  Trash2,
  X,
} from "lucide-react";
import { api } from "../services/api";
import type { MediaAsset, MediaDownloadUrlResponse } from "../types";
import { formatFileSize } from "../utils/media";

interface MediaAssetListProps {
  assets: MediaAsset[];
  loading: boolean;
  onDeleted: (mediaId: string) => void;
}

export function MediaAssetList({ assets, loading, onDeleted }: MediaAssetListProps) {
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [previewingId, setPreviewingId] = useState<string | null>(null);
  const [preview, setPreview] = useState<MediaDownloadUrlResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  async function handlePreview(asset: MediaAsset) {
    setError(null);
    setPreviewingId(asset.id);
    try {
      const data = await api.getMediaDownloadUrl(asset.id);
      if (!mountedRef.current) return;
      setPreview(data);
    } catch (err) {
      if (!mountedRef.current) return;
      setError(err instanceof Error ? err.message : "Could not load playback URL.");
    } finally {
      if (mountedRef.current) {
        setPreviewingId(null);
      }
    }
  }

  async function handleDelete(asset: MediaAsset) {
    setError(null);
    setDeletingId(asset.id);
    try {
      await api.deleteMedia(asset.id);
      if (!mountedRef.current) return;
      if (preview?.media_id === asset.id) {
        setPreview(null);
      }
      onDeleted(asset.id);
    } catch (err) {
      if (!mountedRef.current) return;
      setError(err instanceof Error ? err.message : "Could not delete media asset.");
    } finally {
      if (mountedRef.current) {
        setDeletingId(null);
      }
    }
  }

  if (loading) {
    return (
      <div className="flex items-center gap-2 py-6 text-sm text-stone-500">
        <Loader2 className="h-4 w-4 animate-spin" />
        Loading session media…
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {error && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-xl bg-red-50 p-3 text-xs text-red-800 ring-1 ring-red-200"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {preview && (
        <div className="rounded-2xl border border-amber-200 bg-amber-50/50 p-4">
          <div className="mb-2 flex items-center justify-between gap-2">
            <p className="truncate text-xs font-semibold text-stone-800">
              Previewing: {preview.file_name} (
              {preview.storage_type === "s3" ? "Amazon S3 presigned URL" : "Local Dev Stream"})
            </p>
            <button
              type="button"
              onClick={() => setPreview(null)}
              aria-label="Close media preview"
              className="rounded-lg p-1 text-stone-500 hover:bg-amber-100 hover:text-stone-800"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
          {preview.file_type.startsWith("video/") ? (
            <video src={preview.url} controls className="aspect-video w-full rounded-xl bg-black" />
          ) : (
            <audio src={preview.url} controls className="w-full" />
          )}
        </div>
      )}

      {assets.length === 0 ? (
        <p className="rounded-xl border border-dashed border-stone-200 bg-stone-50 px-4 py-8 text-center text-sm text-stone-500">
          No recordings uploaded to this session yet.
        </p>
      ) : (
        <ul className="divide-y divide-stone-200 rounded-xl border border-stone-200 bg-white">
          {assets.map((asset) => {
            const isVideo = asset.file_type.startsWith("video/");
            const isS3 = asset.storage_type === "s3";
            const statusClasses =
              asset.upload_status === "uploaded"
                ? "bg-emerald-50 text-emerald-700 ring-emerald-200"
                : asset.upload_status === "failed"
                  ? "bg-red-50 text-red-700 ring-red-200"
                  : "bg-amber-50 text-amber-800 ring-amber-200";

            return (
              <li
                key={asset.id}
                className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="flex min-w-0 items-start gap-3">
                  <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-stone-100 text-amber-700">
                    {isVideo ? (
                      <FileVideo className="h-5 w-5" />
                    ) : (
                      <FileAudio className="h-5 w-5" />
                    )}
                  </div>
                  <div className="min-w-0 space-y-1">
                    <p className="truncate text-sm font-medium text-stone-900">{asset.file_name}</p>
                    <div className="flex flex-wrap items-center gap-2 text-xs text-stone-500">
                      <span>{asset.file_type}</span>
                      <span>•</span>
                      <span>{formatFileSize(asset.file_size)}</span>
                      <span>•</span>
                      <span>{new Date(asset.created_at).toLocaleString()}</span>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                      <span
                        className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ${
                          isS3
                            ? "bg-sky-50 text-sky-800 ring-sky-200"
                            : "bg-stone-100 text-stone-700 ring-stone-200"
                        }`}
                      >
                        {isS3 ? (
                          <Cloud className="h-3 w-3" />
                        ) : (
                          <HardDrive className="h-3 w-3" />
                        )}
                        {isS3 ? "Amazon S3" : "Local Dev Storage"}
                      </span>
                      <span
                        className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium capitalize ring-1 ${statusClasses}`}
                      >
                        {asset.upload_status}
                      </span>
                    </div>
                  </div>
                </div>

                <div className="flex shrink-0 items-center gap-2">
                  {asset.upload_status === "uploaded" && (
                    <button
                      type="button"
                      disabled={previewingId === asset.id}
                      onClick={() => handlePreview(asset)}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-stone-300 bg-white px-3 py-1.5 text-xs font-semibold text-stone-700 transition hover:border-amber-400 hover:text-amber-800 disabled:opacity-50"
                    >
                      {previewingId === asset.id ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Play className="h-3.5 w-3.5" />
                      )}
                      Play
                    </button>
                  )}
                  <button
                    type="button"
                    disabled={deletingId === asset.id}
                    onClick={() => handleDelete(asset)}
                    aria-label={`Delete ${asset.file_name}`}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-red-200 bg-white px-3 py-1.5 text-xs font-semibold text-red-700 transition hover:bg-red-50 disabled:opacity-50"
                  >
                    {deletingId === asset.id ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Trash2 className="h-3.5 w-3.5" />
                    )}
                    Delete
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
