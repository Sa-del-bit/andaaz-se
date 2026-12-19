import { Eye, FileAudio, FileText, HelpCircle, MessageSquareText, Mic } from "lucide-react";
import type { ClarificationItem, SessionSourcesResponse } from "../types";

interface SourceProvenanceSummaryProps {
  sources: SessionSourcesResponse | null;
  clarifications?: ClarificationItem[];
}

export function SourceProvenanceSummary({
  sources,
  clarifications = [],
}: SourceProvenanceSummaryProps) {
  const pendingCount = clarifications.filter((c) => c.status === "pending").length;
  const confirmedCount = clarifications.filter((c) => c.status === "confirmed").length;
  const approxCount = clarifications.filter((c) => c.status === "kept_approx").length;
  const dismissedCount = clarifications.filter((c) => c.status === "dismissed").length;

  const clarificationSubtitle =
    clarifications.length === 0
      ? "none yet"
      : [
          pendingCount > 0 ? `${pendingCount} pending` : null,
          confirmedCount > 0 ? `${confirmedCount} confirmed` : null,
          approxCount > 0 ? `${approxCount} approx` : null,
          dismissedCount > 0 ? `${dismissedCount} dismissed` : null,
        ]
          .filter(Boolean)
          .join(" · ");

  const items = [
    {
      label: "Original Transcript",
      count: sources?.original_transcripts.length ?? 0,
      unit: "segments",
      icon: FileText,
      tint: "text-amber-700 bg-amber-50 ring-amber-200",
    },
    {
      label: "Audio-Note Transcripts",
      count: sources?.audio_note_transcripts.length ?? 0,
      unit: "segments",
      icon: MessageSquareText,
      tint: "text-violet-700 bg-violet-50 ring-violet-200",
    },
    {
      label: "User Audio Notes",
      count: sources?.audio_notes.length ?? 0,
      unit: "notes",
      icon: Mic,
      tint: "text-indigo-700 bg-indigo-50 ring-indigo-200",
    },
    {
      label: "User Typed Notes",
      count: sources?.typed_notes.length ?? 0,
      unit: "notes",
      icon: FileAudio,
      tint: "text-emerald-700 bg-emerald-50 ring-emerald-200",
    },
    {
      label: "Visual Observations",
      count: sources?.visual_observations.length ?? 0,
      unit: "cues",
      icon: Eye,
      tint: "text-stone-700 bg-stone-100 ring-stone-200",
    },
  ];

  return (
    <section
      aria-label="Source provenance overview"
      className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6"
    >
      {items.map(({ label, count, unit, icon: Icon, tint }) => (
        <div
          key={label}
          className="flex items-center gap-3 rounded-xl border border-stone-200 bg-white px-3.5 py-3 shadow-xs"
        >
          <div
            className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg ring-1 ${tint}`}
          >
            <Icon className="h-4 w-4" />
          </div>
          <div className="min-w-0">
            <p className="truncate text-[11px] font-medium text-stone-500">{label}</p>
            <p className="text-sm font-semibold text-stone-900">
              {count} <span className="text-xs font-normal text-stone-500">{unit}</span>
            </p>
          </div>
        </div>
      ))}

      <div className="flex items-center gap-3 rounded-xl border border-stone-200 bg-white px-3.5 py-3 shadow-xs">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-amber-50 text-amber-700 ring-1 ring-amber-200">
          <HelpCircle className="h-4 w-4" />
        </div>
        <div className="min-w-0">
          <p className="truncate text-[11px] font-medium text-stone-500">Clarifications</p>
          <p className="truncate text-[11px] font-semibold text-stone-800" title={clarificationSubtitle}>
            {clarificationSubtitle}
          </p>
        </div>
      </div>
    </section>
  );
}
