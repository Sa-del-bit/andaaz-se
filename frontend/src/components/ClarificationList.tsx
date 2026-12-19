import { useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  HelpCircle,
  History,
  Loader2,
  XCircle,
} from "lucide-react";
import { api } from "../services/api";
import type { ClarificationItem, ClarificationRespondStatus } from "../types";

interface ClarificationListProps {
  sessionId: string;
  items: ClarificationItem[];
  onUpdated: () => Promise<void> | void;
}

export function ClarificationList({ sessionId, items, onUpdated }: ClarificationListProps) {
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [submittingId, setSubmittingId] = useState<string | null>(null);
  const [errorById, setErrorById] = useState<Record<string, string>>({});
  const [feedback, setFeedback] = useState<string | null>(null);

  useEffect(() => {
    setDrafts({});
    setSubmittingId(null);
    setErrorById({});
    setFeedback(null);
  }, [sessionId]);

  const pending = items.filter((c) => c.status === "pending");
  const confirmed = items.filter((c) => c.status === "confirmed");
  const keptApprox = items.filter((c) => c.status === "kept_approx");
  const dismissed = items.filter((c) => c.status === "dismissed");

  async function handleRespond(item: ClarificationItem, status: ClarificationRespondStatus) {
    // Never silently confirm a suggested_value when the user left the input blank.
    const typed = (drafts[item.id] ?? "").trim();
    const effectiveResponse =
      status === "confirmed"
        ? typed
        : typed || (status === "kept_approx" ? item.suggested_value?.trim() || "Kept as approximate" : "");

    if (status === "confirmed" && !effectiveResponse) {
      setErrorById((prev) => ({
        ...prev,
        [item.id]: "Please enter a confirmed answer before choosing Confirm.",
      }));
      return;
    }

    setSubmittingId(item.id);
    setErrorById((prev) => {
      const next = { ...prev };
      delete next[item.id];
      return next;
    });
    setFeedback(null);

    try {
      await api.respondToClarification(sessionId, item.id, {
        status,
        user_response: effectiveResponse || null,
      });
      setDrafts((prev) => {
        const next = { ...prev };
        delete next[item.id];
        return next;
      });
      const label =
        status === "confirmed"
          ? "Clarification confirmed."
          : status === "kept_approx"
          ? "Saved as an accepted approximation."
          : "Clarification dismissed as historical note.";
      setFeedback(label);
      await onUpdated();
    } catch (err) {
      setErrorById((prev) => ({
        ...prev,
        [item.id]: err instanceof Error ? err.message : "Failed to save response.",
      }));
    } finally {
      setSubmittingId(null);
    }
  }

  if (items.length === 0) {
    return (
      <section className="rounded-2xl border border-dashed border-stone-300 bg-white p-6 text-center text-sm text-stone-500">
        No clarification questions for this cooking session yet.
      </section>
    );
  }

  return (
    <section aria-label="Clarification review" className="space-y-5">
      {feedback && (
        <div
          role="status"
          className="flex items-center gap-2 rounded-xl bg-emerald-50 px-4 py-2.5 text-xs font-medium text-emerald-800 ring-1 ring-emerald-200"
        >
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          <span>{feedback}</span>
        </div>
      )}

      {/* Pending */}
      <div className="space-y-3 rounded-2xl border border-amber-200 bg-white p-5 shadow-xs">
        <div className="flex items-center justify-between gap-2">
          <h4 className="flex items-center gap-2 text-sm font-semibold text-amber-900">
            <Clock className="h-4 w-4 text-amber-600" />
            Pending Clarifications
          </h4>
          <span className="rounded-full bg-amber-100 px-2.5 py-0.5 text-xs font-semibold text-amber-900">
            {pending.length}
          </span>
        </div>

        {pending.length === 0 ? (
          <p className="text-xs text-stone-500">
            All clarifications have been reviewed. You can finalize the recipe or re-synthesize to
            incorporate your confirmed answers.
          </p>
        ) : (
          <ul className="space-y-3">
            {pending.map((item) => {
              const busy = submittingId === item.id;
              const value = drafts[item.id] ?? "";
              const errMsg = errorById[item.id];
              return (
                <li
                  key={item.id}
                  className="space-y-3 rounded-xl border border-amber-200 bg-amber-50/40 p-4"
                >
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <p className="text-sm font-semibold text-stone-900">{item.question}</p>
                      {item.category && (
                        <span className="rounded-full bg-white px-2 py-0.5 text-[11px] font-medium text-stone-600 ring-1 ring-stone-200">
                          {item.category.replace(/_/g, " ")}
                        </span>
                      )}
                    </div>
                    {item.field_reference && (
                      <p className="text-xs text-stone-500">Applies to: {item.field_reference}</p>
                    )}
                    {item.suggested_value && (
                      <div className="flex flex-wrap items-center gap-2 text-xs text-stone-600">
                        <span>
                          Suggested from evidence:{" "}
                          <strong className="text-stone-800">{item.suggested_value}</strong>
                        </span>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() =>
                            setDrafts((prev) => ({
                              ...prev,
                              [item.id]: item.suggested_value ?? "",
                            }))
                          }
                          className="rounded-md bg-white px-2 py-0.5 text-[11px] font-medium text-amber-800 ring-1 ring-amber-200 transition hover:bg-amber-100 disabled:opacity-60"
                        >
                          Use suggestion
                        </button>
                      </div>
                    )}
                  </div>

                  <div className="space-y-2">
                    <label
                      htmlFor={`clar-input-${item.id}`}
                      className="block text-xs font-medium text-stone-700"
                    >
                      Your answer or note
                    </label>
                    <input
                      id={`clar-input-${item.id}`}
                      type="text"
                      value={value}
                      disabled={busy}
                      onChange={(e) =>
                        setDrafts((prev) => ({ ...prev, [item.id]: e.target.value }))
                      }
                      placeholder={
                        item.suggested_value
                          ? `e.g. ${item.suggested_value}`
                          : "Enter exact measurement or family tip..."
                      }
                      className="w-full rounded-xl border border-stone-300 bg-white px-3 py-2 text-sm text-stone-900 focus:border-amber-500 focus:outline-none focus:ring-2 focus:ring-amber-200 disabled:bg-stone-100"
                    />
                  </div>

                  {errMsg && (
                    <p
                      role="alert"
                      className="flex items-center gap-1.5 text-xs font-medium text-red-700"
                    >
                      <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                      {errMsg}
                    </p>
                  )}

                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleRespond(item, "confirmed")}
                      className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-emerald-700 disabled:opacity-60"
                    >
                      {busy ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <CheckCircle2 className="h-3.5 w-3.5" />
                      )}
                      Confirm
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleRespond(item, "kept_approx")}
                      className="inline-flex items-center gap-1.5 rounded-xl bg-amber-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-amber-700 disabled:opacity-60"
                    >
                      <HelpCircle className="h-3.5 w-3.5" />
                      Keep approximate
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleRespond(item, "dismissed")}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-stone-300 bg-white px-3 py-1.5 text-xs font-semibold text-stone-700 transition hover:bg-stone-100 disabled:opacity-60"
                    >
                      <XCircle className="h-3.5 w-3.5" />
                      Dismiss
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {/* Confirmed / Kept Approximate / Dismissed summary groups */}
      <div className="grid gap-4 md:grid-cols-3">
        <div className="space-y-2 rounded-2xl border border-emerald-200 bg-white p-4">
          <h5 className="flex items-center justify-between text-xs font-semibold uppercase tracking-wide text-emerald-800">
            <span>Confirmed</span>
            <span>{confirmed.length}</span>
          </h5>
          {confirmed.length === 0 ? (
            <p className="text-xs text-stone-400">None yet.</p>
          ) : (
            <ul className="space-y-2">
              {confirmed.map((item) => (
                <li
                  key={item.id}
                  className="rounded-lg bg-emerald-50/70 p-2.5 text-xs ring-1 ring-emerald-200"
                >
                  <p className="font-medium text-stone-800">{item.question}</p>
                  <p className="mt-1 font-semibold text-emerald-900">
                    {item.user_response ?? "Confirmed"}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="space-y-2 rounded-2xl border border-amber-200 bg-white p-4">
          <h5 className="flex items-center justify-between text-xs font-semibold uppercase tracking-wide text-amber-800">
            <span>Kept approximate</span>
            <span>{keptApprox.length}</span>
          </h5>
          {keptApprox.length === 0 ? (
            <p className="text-xs text-stone-400">None yet.</p>
          ) : (
            <ul className="space-y-2">
              {keptApprox.map((item) => (
                <li
                  key={item.id}
                  className="rounded-lg bg-amber-50/70 p-2.5 text-xs ring-1 ring-amber-200"
                >
                  <p className="font-medium text-stone-800">{item.question}</p>
                  <p className="mt-1 text-amber-900">
                    {item.user_response ?? item.suggested_value ?? "Kept approximate"}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="space-y-2 rounded-2xl border border-stone-200 bg-white p-4">
          <h5 className="flex items-center justify-between text-xs font-semibold uppercase tracking-wide text-stone-600">
            <span className="inline-flex items-center gap-1">
              <History className="h-3.5 w-3.5" />
              Dismissed (history)
            </span>
            <span>{dismissed.length}</span>
          </h5>
          {dismissed.length === 0 ? (
            <p className="text-xs text-stone-400">None yet.</p>
          ) : (
            <ul className="space-y-2">
              {dismissed.map((item) => (
                <li
                  key={item.id}
                  className="rounded-lg bg-stone-50 p-2.5 text-xs text-stone-600 ring-1 ring-stone-200"
                >
                  <p className="line-through">{item.question}</p>
                  {item.user_response && <p className="mt-1 italic">{item.user_response}</p>}
                  <p className="mt-1 text-[10px] text-stone-500">
                    Kept as history only — never used as accepted recipe evidence.
                  </p>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </section>
  );
}
