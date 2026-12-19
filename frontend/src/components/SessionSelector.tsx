import { useState, type FormEvent } from "react";
import { FolderOpen, Plus, Loader2 } from "lucide-react";
import type { CookingSession } from "../types";

interface SessionSelectorProps {
  sessions: CookingSession[];
  activeSessionId: string | null;
  loading: boolean;
  onSelect: (sessionId: string) => void;
  onCreate: (title: string) => Promise<void>;
}

export function SessionSelector({
  sessions,
  activeSessionId,
  loading,
  onSelect,
  onCreate,
}: SessionSelectorProps) {
  const [title, setTitle] = useState("");
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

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

  return (
    <section
      aria-label="Cooking session selection"
      className="rounded-2xl border border-stone-200 bg-white p-5 shadow-xs"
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
            <select
              id="session-select"
              value={activeSessionId ?? ""}
              onChange={(e) => onSelect(e.target.value)}
              className="w-full rounded-xl border border-stone-300 bg-stone-50 px-3.5 py-2.5 text-sm font-medium text-stone-900 focus:border-amber-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-amber-500/20"
            >
              {sessions.map((session) => (
                <option key={session.id} value={session.id}>
                  {session.title} ({session.status})
                </option>
              ))}
            </select>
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
              onChange={(e) => {
                setTitle(e.target.value);
                if (error) setError(null);
              }}
              placeholder="e.g., Nani's Gajar Halwa"
              maxLength={255}
              className="w-full rounded-xl border border-stone-300 bg-white px-3.5 py-2.5 text-sm text-stone-900 placeholder:text-stone-400 focus:border-amber-500 focus:outline-none focus:ring-2 focus:ring-amber-500/20 sm:w-64"
            />
          </div>
          <button
            type="submit"
            disabled={creating}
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

      {error && (
        <p role="alert" className="mt-2 text-xs font-medium text-red-700">
          {error}
        </p>
      )}
    </section>
  );
}
