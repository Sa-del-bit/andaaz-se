import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Eye,
  Flame,
  HelpCircle,
  MessageSquare,
  Mic,
  Sparkles,
  Users,
} from "lucide-react";
import type {
  QuantityPrecision,
  Recipe,
  RecipeCookingCue,
  RecipeIngredient,
  RecipeSourceRef,
  RecipeStatus,
  RecipeStep,
} from "../types";

interface RecipeViewProps {
  recipe: Recipe;
  isLatest: boolean;
}

const SOURCE_LABELS: Record<string, string> = {
  transcript_segment: "Original transcript",
  audio_note_transcript: "Audio-note transcript",
  audio_note: "Audio note",
  typed_note: "Typed note",
  visual_observation: "Visual observation",
  clarification: "User clarification",
};

const SOURCE_STYLES: Record<string, string> = {
  transcript_segment: "bg-stone-100 text-stone-700 ring-stone-200",
  audio_note_transcript: "bg-indigo-50 text-indigo-700 ring-indigo-200",
  audio_note: "bg-violet-50 text-violet-700 ring-violet-200",
  typed_note: "bg-sky-50 text-sky-700 ring-sky-200",
  visual_observation: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  clarification: "bg-amber-50 text-amber-800 ring-amber-200",
};

function formatTimestamp(seconds: number | null | undefined, isEstimated?: boolean | null): string | null {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) return null;
  const total = Math.max(0, Math.floor(seconds));
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  const formatted = `${mins}:${secs.toString().padStart(2, "0")}`;
  return isEstimated ? `~${formatted} (estimated)` : formatted;
}

function statusBadge(status: RecipeStatus) {
  switch (status) {
    case "finalized":
      return {
        label: "Finalized",
        cls: "bg-emerald-50 text-emerald-800 ring-emerald-200",
        Icon: CheckCircle2,
      };
    case "needs_clarification":
      return {
        label: "Needs clarification",
        cls: "bg-amber-50 text-amber-800 ring-amber-200",
        Icon: AlertTriangle,
      };
    default:
      return {
        label: "Draft",
        cls: "bg-stone-100 text-stone-700 ring-stone-200",
        Icon: Sparkles,
      };
  }
}

function precisionBadge(precision: QuantityPrecision, isUncertain: boolean) {
  switch (precision) {
    case "exact":
      return isUncertain
        ? { label: "Check value", cls: "bg-amber-50 text-amber-800 ring-amber-200" }
        : { label: "Exact", cls: "bg-emerald-50 text-emerald-700 ring-emerald-200" };
    case "estimated":
      return { label: "Estimated", cls: "bg-sky-50 text-sky-700 ring-sky-200" };
    case "approximate":
      return { label: "Approximate", cls: "bg-amber-50 text-amber-800 ring-amber-200" };
    default:
      return { label: "Unknown", cls: "bg-rose-50 text-rose-700 ring-rose-200" };
  }
}

function formatQuantity(ing: RecipeIngredient): string {
  if (ing.quantity_text && ing.quantity_text.trim()) {
    return ing.quantity_text.trim();
  }
  if (ing.numeric_value !== null && ing.numeric_value !== undefined) {
    return `${ing.numeric_value}${ing.unit ? ` ${ing.unit}` : ""}`;
  }
  if (ing.estimated_min !== null && ing.estimated_min !== undefined) {
    const maxPart =
      ing.estimated_max !== null && ing.estimated_max !== undefined
        ? `–${ing.estimated_max}`
        : "";
    return `${ing.estimated_min}${maxPart}${ing.unit ? ` ${ing.unit}` : ""}`;
  }
  return "Quantity not stated";
}

function SourceRefChips({ refs }: { refs?: RecipeSourceRef[] | null }) {
  if (!refs || refs.length === 0) return null;
  const uniqueTypes = Array.from(new Set(refs.map((r) => r.source_type)));
  return (
    <div className="flex flex-wrap gap-1.5">
      {uniqueTypes.map((type) => (
        <span
          key={type}
          className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ${
            SOURCE_STYLES[type] ?? "bg-stone-100 text-stone-700 ring-stone-200"
          }`}
        >
          {SOURCE_LABELS[type] ?? type}
        </span>
      ))}
    </div>
  );
}

function StepSection({
  title,
  steps,
  icon: Icon,
}: {
  title: string;
  steps: RecipeStep[];
  icon: typeof Flame;
}) {
  if (steps.length === 0) return null;
  const ordered = [...steps].sort((a, b) => a.step_number - b.step_number);

  return (
    <section className="space-y-3">
      <h4 className="flex items-center gap-2 text-sm font-semibold text-stone-900">
        <Icon className="h-4 w-4 text-amber-600" />
        {title}
      </h4>
      <ol className="space-y-3">
        {ordered.map((step) => {
          const tsLabel = formatTimestamp(step.timestamp_start, step.timestamp_is_estimated);
          return (
            <li
              key={`${title}-${step.step_number}`}
              className={`rounded-xl border p-4 ${
                step.is_uncertain
                  ? "border-amber-200 bg-amber-50/40"
                  : "border-stone-200 bg-white"
              }`}
            >
              <div className="flex items-start gap-3">
                <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-amber-100 text-xs font-bold text-amber-800">
                  {step.step_number}
                </span>
                <div className="min-w-0 flex-1 space-y-2">
                  <p className="text-sm leading-relaxed text-stone-800">{step.instruction}</p>

                  <div className="flex flex-wrap items-center gap-2 text-xs text-stone-600">
                    {step.duration_text && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-stone-100 px-2.5 py-0.5 font-medium">
                        <Clock className="h-3 w-3" />
                        {step.duration_text}
                      </span>
                    )}
                    {step.temperature_text && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-orange-50 px-2.5 py-0.5 font-medium text-orange-800 ring-1 ring-orange-200">
                        <Flame className="h-3 w-3" />
                        {step.temperature_text}
                      </span>
                    )}
                    {tsLabel && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-stone-100 px-2.5 py-0.5 font-mono text-[11px] text-stone-600">
                        {tsLabel}
                      </span>
                    )}
                    {step.is_uncertain && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-2.5 py-0.5 font-medium text-amber-900">
                        <HelpCircle className="h-3 w-3" />
                        Details incomplete
                      </span>
                    )}
                  </div>

                  <SourceRefChips refs={step.source_refs} />
                </div>
              </div>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

function isVisualCue(cue: RecipeCookingCue): boolean {
  return cue.modality === "visual" || cue.cue_type === "visual";
}

export function RecipeView({ recipe, isLatest }: RecipeViewProps) {
  const badge = statusBadge(recipe.status);
  const StatusIcon = badge.Icon;

  const visualCues = (recipe.cooking_cues ?? []).filter(isVisualCue);
  const spokenCues = (recipe.cooking_cues ?? []).filter((cue) => !isVisualCue(cue));

  return (
    <div className="space-y-6">
      {/* Overview */}
      <article className="rounded-2xl border border-stone-200 bg-white p-6 shadow-xs">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-xl font-bold tracking-tight text-stone-900">{recipe.title}</h3>
              <span className="rounded-full bg-stone-100 px-2.5 py-0.5 text-xs font-semibold text-stone-700">
                v{recipe.version}
                {isLatest ? " · Latest" : " · Earlier version"}
              </span>
            </div>
            {recipe.description && (
              <p className="max-w-3xl text-sm leading-relaxed text-stone-600">
                {recipe.description}
              </p>
            )}
          </div>

          <span
            className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold ring-1 ${badge.cls}`}
          >
            <StatusIcon className="h-3.5 w-3.5" />
            {badge.label}
          </span>
        </div>

        <div className="mt-4 flex flex-wrap items-center gap-4 border-t border-stone-100 pt-4 text-xs text-stone-600">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1 font-medium text-stone-800">
              <Users className="h-3.5 w-3.5 text-amber-600" />
              Servings:
            </span>
            {recipe.servings_text ? (
              <>
                <span className="font-semibold text-stone-900">{recipe.servings_text}</span>
                <SourceRefChips refs={recipe.servings_source_refs} />
              </>
            ) : (
              <span className="italic text-stone-500">Not specified in available evidence</span>
            )}
          </div>

          {recipe.source_summary?.has_estimated_timestamps && (
            <span className="rounded-full bg-amber-50 px-2.5 py-0.5 text-[11px] font-medium text-amber-800 ring-1 ring-amber-200">
              Some video timestamps are estimated (~)
            </span>
          )}
          {recipe.source_summary?.partial_sources_used && (
            <span className="rounded-full bg-sky-50 px-2.5 py-0.5 text-[11px] font-medium text-sky-800 ring-1 ring-sky-200">
              Built from partial evidence sources
            </span>
          )}
        </div>
      </article>

      {/* Ingredients */}
      <section className="space-y-3 rounded-2xl border border-stone-200 bg-white p-6 shadow-xs">
        <div className="flex items-center justify-between">
          <h4 className="text-sm font-semibold text-stone-900">Ingredients</h4>
          <span className="text-xs text-stone-500">
            {recipe.ingredients.length}{" "}
            {recipe.ingredients.length === 1 ? "ingredient" : "ingredients"}
          </span>
        </div>

        {recipe.ingredients.length === 0 ? (
          <p className="text-sm text-stone-500">
            No ingredients were extracted from the available evidence.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[560px] text-left text-sm">
              <thead className="border-b border-stone-200 text-xs uppercase tracking-wide text-stone-500">
                <tr>
                  <th className="py-2 pr-4 font-semibold">Ingredient</th>
                  <th className="py-2 pr-4 font-semibold">Quantity</th>
                  <th className="py-2 pr-4 font-semibold">Status</th>
                  <th className="py-2 font-semibold">Sources</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-stone-100">
                {recipe.ingredients.map((ing, idx) => {
                  const pBadge = precisionBadge(ing.precision, ing.is_uncertain);
                  return (
                    <tr key={`${ing.name}-${idx}`} className="align-top">
                      <td className="py-3 pr-4">
                        <p className="font-medium text-stone-900">{ing.name}</p>
                        {ing.conflict_note && (
                          <p className="mt-1 text-xs text-amber-800">
                            Conflict: {ing.conflict_note}
                          </p>
                        )}
                      </td>
                      <td className="py-3 pr-4 text-stone-700">
                        <span
                          className={
                            ing.precision === "unknown" ? "italic text-rose-700" : "font-medium"
                          }
                        >
                          {formatQuantity(ing)}
                        </span>
                        {typeof ing.confidence === "number" && (
                          <span className="ml-2 text-[11px] text-stone-500">
                            ({Math.round(ing.confidence * 100)}% conf.)
                          </span>
                        )}
                      </td>
                      <td className="py-3 pr-4">
                        <span
                          className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ${pBadge.cls}`}
                        >
                          {pBadge.label}
                        </span>
                      </td>
                      <td className="py-3">
                        <SourceRefChips refs={ing.source_refs} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Steps */}
      <div className="space-y-6 rounded-2xl border border-stone-200 bg-white p-6 shadow-xs">
        <StepSection title="Preparation Steps" steps={recipe.preparation_steps} icon={Sparkles} />
        <StepSection title="Cooking Steps" steps={recipe.cooking_steps} icon={Flame} />
        {recipe.preparation_steps.length === 0 && recipe.cooking_steps.length === 0 && (
          <p className="text-sm text-stone-500">
            No step-by-step instructions were established from the available evidence yet.
          </p>
        )}
      </div>

      {/* Cooking Cues: Visual vs Spoken Sensory */}
      {(visualCues.length > 0 || spokenCues.length > 0) && (
        <section className="grid gap-4 md:grid-cols-2">
          <div className="space-y-3 rounded-2xl border border-emerald-200 bg-emerald-50/40 p-5">
            <h4 className="flex items-center gap-2 text-sm font-semibold text-emerald-900">
              <Eye className="h-4 w-4 text-emerald-700" />
              Visual Cooking Cues (from video)
            </h4>
            {visualCues.length === 0 ? (
              <p className="text-xs text-stone-600">No visual readiness cues recorded.</p>
            ) : (
              <ul className="space-y-2.5">
                {visualCues.map((cue, idx) => {
                  const tsLabel = formatTimestamp(cue.timestamp, cue.timestamp_is_estimated);
                  return (
                    <li
                      key={`vis-${idx}`}
                      className="space-y-1.5 rounded-xl bg-white p-3 text-sm text-stone-800 ring-1 ring-emerald-200"
                    >
                      <p>{cue.cue}</p>
                      <div className="flex flex-wrap items-center gap-2">
                        {tsLabel && (
                          <span className="rounded-full bg-stone-100 px-2 py-0.5 font-mono text-[11px] text-stone-600">
                            {tsLabel}
                          </span>
                        )}
                        <SourceRefChips refs={cue.source_refs} />
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>

          <div className="space-y-3 rounded-2xl border border-indigo-200 bg-indigo-50/40 p-5">
            <h4 className="flex items-center gap-2 text-sm font-semibold text-indigo-900">
              <Mic className="h-4 w-4 text-indigo-700" />
              Spoken Sensory Cues (aroma, taste, sound)
            </h4>
            {spokenCues.length === 0 ? (
              <p className="text-xs text-stone-600">
                No spoken smell, taste, or sound cues recorded.
              </p>
            ) : (
              <ul className="space-y-2.5">
                {spokenCues.map((cue, idx) => (
                  <li
                    key={`spk-${idx}`}
                    className="space-y-1.5 rounded-xl bg-white p-3 text-sm text-stone-800 ring-1 ring-indigo-200"
                  >
                    <p>{cue.cue}</p>
                    <SourceRefChips refs={cue.source_refs} />
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
      )}

      {/* Uncertainties & Conflicts */}
      {recipe.uncertainties.length > 0 && (
        <section className="space-y-3 rounded-2xl border border-amber-200 bg-amber-50/60 p-6">
          <h4 className="flex items-center gap-2 text-sm font-semibold text-amber-900">
            <MessageSquare className="h-4 w-4 text-amber-700" />
            Uncertainties &amp; Conflicting Evidence ({recipe.uncertainties.length})
          </h4>
          <ul className="space-y-3">
            {recipe.uncertainties.map((item, idx) => (
              <li
                key={`unc-${idx}`}
                className="space-y-2 rounded-xl bg-white p-4 text-sm ring-1 ring-amber-200"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold text-stone-900">{item.field_reference}</span>
                  {item.kind && (
                    <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-medium text-amber-900">
                      {item.kind.replace(/_/g, " ")}
                    </span>
                  )}
                </div>
                <p className="text-stone-700">{item.reason}</p>
                {item.conflicting_statements && item.conflicting_statements.length > 0 && (
                  <ul className="list-disc space-y-1 pl-5 text-xs text-stone-600">
                    {item.conflicting_statements.map((stmt, sIdx) => (
                      <li key={sIdx}>&ldquo;{stmt}&rdquo;</li>
                    ))}
                  </ul>
                )}
                <SourceRefChips refs={item.source_refs} />
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
