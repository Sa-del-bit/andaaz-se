import { Eye, FileAudio, FileText, Mic } from "lucide-react";
import type { SessionSourcesResponse } from "../types";

interface SourceProvenanceSummaryProps {
  sources: SessionSourcesResponse | null;
}

export function SourceProvenanceSummary({ sources }: SourceProvenanceSummaryProps) {
  const items = [
    {
      label: "Original Transcript",
      count: sources?.original_transcripts.length ?? 0,
      unit: "segments",
      icon: FileText,
      tint: "text-amber-700 bg-amber-50 ring-amber-200",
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
      className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4"
    >
      {items.map(({ label, count, unit, icon: Icon, tint }) => (
        <div
          key={label}
          className="flex items-center gap-3 rounded-xl border border-stone-200 bg-white px-4 py-3 shadow-xs"
        >
          <div className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg ring-1 ${tint}`}>
            <Icon className="h-4 w-4" />
          </div>
          <div className="min-w-0">
            <p className="truncate text-xs font-medium text-stone-500">{label}</p>
            <p className="text-sm font-semibold text-stone-900">
              {count} <span className="text-xs font-normal text-stone-500">{unit}</span>
            </p>
          </div>
        </div>
      ))}
    </section>
  );
}
