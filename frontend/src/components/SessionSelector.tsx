import { useEffect, useState, type FormEvent } from "react";
import { AlertCircle, FolderOpen, Loader2, Plus, Trash2 } from "lucide-react";
import type { CookingSession } from "../types";

interface SessionSelectorProps {
  sessions: CookingSession[];
  activeSessionId: string | null;
  loading: boolean;
  onSelect: (sessionId: string) => void;
  onCreate: (title: string) => Promise<void>;
  onDelete: (sessionId: string) => Promise<void>;
}

export function SessionSelector({
  sessions,
  activeSessionId,
  loading,
  onSelect,
  onCreate,
  onDelete,
}: SessionSelectorProps) {
  const [title, setTitle] = useState("");
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const activeSession = sessions.find((s) => s.id === activeSessionId) ?? null;

  useEffect(() => {
    setConfirmingDelete(false);
    setDeleteError(null);
  }, [activeSessionId]);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const trimmed = title.trim();
    if (!trimmed) {
      setError("Enter a recipe session title first.");
      return;
    }
    setCreating(true);
    setError(null);
    try {
      await onCreate(trimmed);
      setTitle("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create session.");
    } finally {
      setCreating(false);
    }
  }

  async function handleConfirmDelete() {
    if (!activeSession || deleting) return;
    setDeleting(true);
    setDeleteError(null);
    try {
      await onDelete(activeSession.id);
      setConfirmingDelete(false);
    } catch (err) {
      setDeleteError(err instanceof Error ? err.message : "Could not delete session.");
    } finally {
      setDeleting(false);
    }
  }

  return (
    <section
      aria-label="Cooking session selection"
      className="space-y-4 rounded-2xl border border-stone-200 bg-white p-5 shadow-xs"
    >
      <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
        <div className="min-w-0 flex-1 space-y-1.5">
          <label
            htmlFor="session-select"
            className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-stone-500"
          >
            <FolderOpen className="h-3.5 w-3.5 text-amber-600" />
            Active Cooking Session
          </label>
          {loading ? (
            <div className="flex items-center gap-2 py-2 text-sm text-stone-500">
              <Loader2 className="h-4 w-4 animate-spin" />
              Loading sessions…
            </div>
          ) : sessions.length === 0 ? (
            <p className="py-1.5 text-sm text-stone-500">
              No sessions yet. Create your first cooking session to start uploading or recording.
            </p>
          ) : (
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
              <select
                id="session-select"
                value={activeSessionId ?? ""}
                disabled={deleting}
                onChange={(e) => onSelect(e.target.value)}
                className="w-full rounded-xl border border-stone-300 bg-stone-50 px-3.5 py-2.5 text-sm font-medium text-stone-900 focus:border-amber-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-amber-500/20 disabled:opacity-60"
              >
                {sessions.map((session) => (
                  <option key={session.id} value={session.id}>
                    {session.title} ({session.status})
                  </option>
                ))}
              </select>
              {activeSession && (
                <button
                  type="button"
                  disabled={deleting}
                  onClick={() => {
                    setDeleteError(null);
                    setConfirmingDelete((prev) => !prev);
                  }}
                  aria-label={`Delete session ${activeSession.title}`}
                  className="inline-flex shrink-0 items-center justify-center gap-1.5 rounded-xl border border-red-200 bg-white px-3.5 py-2.5 text-xs font-semibold text-red-700 transition hover:bg-red-50 focus:outline-none focus:ring-2 focus:ring-red-500/30 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  Delete Session
                </button>
              )}
            </div>
          )}
        </div>

        <form onSubmit={handleSubmit} className="flex flex-col gap-2 sm:flex-row sm:items-end">
          <div className="space-y-1.5">
            <label
              htmlFor="new-session-title"
              className="block text-xs font-semibold uppercase tracking-wide text-stone-500"
            >
              New Session
            </label>
            <input
              id="new-session-title"
              type="text"
              value={title}
              disabled={deleting}
              onChange={(e) => {
                setTitle(e.target.value);
                if (error) setError(null);
              }}
              placeholder="e.g., Nani's Gajar Halwa"
              maxLength={255}
              className="w-full rounded-xl border border-stone-300 bg-white px-3.5 py-2.5 text-sm text-stone-900 placeholder:text-stone-400 focus:border-amber-500 focus:outline-none focus:ring-2 focus:ring-amber-500/20 disabled:opacity-60 sm:w-64"
            />
          </div>
          <button
            type="submit"
            disabled={creating || deleting}
            className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-amber-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-amber-700 focus:outline-none focus:ring-2 focus:ring-amber-500/40 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {creating ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Plus className="h-4 w-4" />
            )}
            Create
          </button>
        </form>
      </div>

      {confirmingDelete && activeSession && (
        <div
          role="alertdialog"
          aria-labelledby="delete-session-title"
          className="space-y-3 rounded-xl border border-red-200 bg-red-50/70 p-4 text-xs text-red-950"
        >
          <p id="delete-session-title" className="font-semibold">
            Permanently delete &ldquo;{activeSession.title}&rdquo;?
          </p>
          <p className="text-red-900">
            This permanently removes the session along with its uploaded media, transcripts, notes,
            extracted frames, visual observations, clarifications, and generated recipes. Active
            analysis or synthesis jobs must finish before deletion is allowed.
          </p>

          {deleteError && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-lg bg-white px-3 py-2 text-xs font-medium text-red-800 ring-1 ring-red-200"
            >
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>{deleteError}</span>
            </div>
          )}

          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={deleting}
              onClick={() => void handleConfirmDelete()}
              className="inline-flex items-center gap-1.5 rounded-xl bg-red-600 px-3.5 py-1.5 font-semibold text-white transition hover:bg-red-700 disabled:opacity-60"
            >
              {deleting ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Trash2 className="h-3.5 w-3.5" />
              )}
              {deleting ? "Deleting…" : "Confirm Delete"}
            </button>
            <button
              type="button"
              disabled={deleting}
              onClick={() => {
                setConfirmingDelete(false);
                setDeleteError(null);
              }}
              className="rounded-xl border border-stone-300 bg-white px-3.5 py-1.5 font-semibold text-stone-700 transition hover:bg-stone-100 disabled:opacity-60"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {error && (
        <p role="alert" className="text-xs font-medium text-red-700">
          {error}
        </p>
      )}
    </section>
  );
}
