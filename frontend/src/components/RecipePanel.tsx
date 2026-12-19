import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  ChefHat,
  History,
  Loader2,
  RefreshCw,
  Sparkles,
} from "lucide-react";
import { api } from "../services/api";
import type {
  ClarificationItem,
  ConfigReadinessResponse,
  Recipe,
  RecipeSynthesisJob,
  RecipeVersionSummary,
} from "../types";
import { ClarificationList } from "./ClarificationList";
import { RecipeView } from "./RecipeView";

interface RecipePanelProps {
  sessionId: string;
  config: ConfigReadinessResponse | null;
  hasUsableSources: boolean;
  onUpdated: () => Promise<void> | void;
}

const POLL_INTERVAL_MS = 2500;

function isJobActive(job: RecipeSynthesisJob | null | undefined): boolean {
  return job?.status === "queued" || job?.status === "running";
}

export function RecipePanel({
  sessionId,
  config,
  hasUsableSources,
  onUpdated,
}: RecipePanelProps) {
  const activeSessionRef = useRef(sessionId);
  activeSessionRef.current = sessionId;

  const [loading, setLoading] = useState(true);
  const [jobs, setJobs] = useState<RecipeSynthesisJob[]>([]);
  const [versions, setVersions] = useState<RecipeVersionSummary[]>([]);
  const [selectedRecipe, setSelectedRecipe] = useState<Recipe | null>(null);
  const [selectedRecipeId, setSelectedRecipeId] = useState<string | null>(null);
  const [clarifications, setClarifications] = useState<ClarificationItem[]>([]);

  const [starting, setStarting] = useState(false);
  const [finalizing, setFinalizing] = useState(false);
  const [showForceConfirm, setShowForceConfirm] = useState(false);
  const [showFinalizeConfirm, setShowFinalizeConfirm] = useState(false);

  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);
  const [retainedApproxInfo, setRetainedApproxInfo] = useState<number | null>(null);

  const synthesisReady = Boolean(config?.strands_available && config?.bedrock_ready);
  const latestJob = jobs[0] ?? null;
  const activeJob = jobs.find((j) => isJobActive(j)) ?? null;
  const latestVersion = versions[0] ?? null;
  const pendingCount = clarifications.filter((c) => c.status === "pending").length;

  const loadWorkspace = useCallback(
    async (targetSessionId: string, preferredRecipeId?: string | null) => {
      const [jobList, versionList, clarList] = await Promise.all([
        api.listSynthesisJobs(targetSessionId),
        api.listRecipes(targetSessionId),
        api.listClarifications(targetSessionId),
      ]);
      if (activeSessionRef.current !== targetSessionId) return;

      setJobs(jobList);
      setVersions(versionList);
      setClarifications(clarList);

      const recipeIdToLoad =
        preferredRecipeId && versionList.some((v) => v.id === preferredRecipeId)
          ? preferredRecipeId
          : versionList[0]?.id ?? null;

      if (!recipeIdToLoad) {
        setSelectedRecipe(null);
        setSelectedRecipeId(null);
        return;
      }

      const fullRecipe = await api.getRecipe(targetSessionId, recipeIdToLoad);
      if (activeSessionRef.current !== targetSessionId) return;

      setSelectedRecipe(fullRecipe);
      setSelectedRecipeId(fullRecipe.id);
    },
    []
  );

  // Initial load + reset cleanly whenever sessionId changes
  useEffect(() => {
    let active = true;
    setLoading(true);
    setJobs([]);
    setVersions([]);
    setSelectedRecipe(null);
    setSelectedRecipeId(null);
    setClarifications([]);
    setError(null);
    setSuccessMsg(null);
    setShowForceConfirm(false);
    setShowFinalizeConfirm(false);
    setRetainedApproxInfo(null);

    loadWorkspace(sessionId)
      .catch((err) => {
        if (!active || activeSessionRef.current !== sessionId) return;
        setError(err instanceof Error ? err.message : "Failed to load recipe workspace.");
      })
      .finally(() => {
        if (active && activeSessionRef.current === sessionId) {
          setLoading(false);
        }
      });

    return () => {
      active = false;
    };
  }, [sessionId, loadWorkspace]);

  // Poll strictly while an active synthesis job exists; stop immediately on terminal state
  useEffect(() => {
    if (!activeJob) return;
    const jobId = activeJob.id;
    const targetSessionId = sessionId;
    let active = true;
    let timer: number | undefined;

    const poll = async () => {
      try {
        const updatedJob = await api.getSynthesisJob(jobId, targetSessionId);
        if (!active || activeSessionRef.current !== targetSessionId) return;

        setJobs((prev) => prev.map((j) => (j.id === updatedJob.id ? updatedJob : j)));

        if (isJobActive(updatedJob)) {
          timer = window.setTimeout(() => void poll(), POLL_INTERVAL_MS);
          return;
        }

        // Terminal state reached: refresh full workspace once and notify parent
        await loadWorkspace(targetSessionId);
        if (!active || activeSessionRef.current !== targetSessionId) return;
        if (updatedJob.status === "completed") {
          setSuccessMsg("Recipe synthesis completed. Review the generated version below.");
          setError(null);
        } else {
          setError(updatedJob.error_message || "Recipe synthesis failed.");
        }
        await onUpdated();
      } catch (err) {
        if (!active || activeSessionRef.current !== targetSessionId) return;
        setError(
          err instanceof Error ? err.message : "Failed to check synthesis job status."
        );
      }
    };

    timer = window.setTimeout(() => void poll(), POLL_INTERVAL_MS);
    return () => {
      active = false;
      if (timer !== undefined) {
        window.clearTimeout(timer);
      }
    };
  }, [activeJob?.id, sessionId, loadWorkspace, onUpdated]);

  async function handleSelectVersion(recipeId: string) {
    if (recipeId === selectedRecipeId) return;
    const targetSessionId = sessionId;
    setError(null);
    try {
      const fullRecipe = await api.getRecipe(targetSessionId, recipeId);
      if (activeSessionRef.current !== targetSessionId) return;
      setSelectedRecipe(fullRecipe);
      setSelectedRecipeId(fullRecipe.id);
      setShowFinalizeConfirm(false);
    } catch (err) {
      if (activeSessionRef.current !== targetSessionId) return;
      setError(err instanceof Error ? err.message : "Failed to load selected recipe version.");
    }
  }

  async function handleStartSynthesis(forceResynthesize: boolean) {
    if (starting || activeJob) return;
    const targetSessionId = sessionId;
    setStarting(true);
    setError(null);
    setSuccessMsg(null);
    setShowForceConfirm(false);
    setRetainedApproxInfo(null);

    try {
      const job = await api.startRecipeSynthesis(targetSessionId, {
        force_resynthesize: forceResynthesize,
      });
      if (activeSessionRef.current !== targetSessionId) return;

      setJobs((prev) => [job, ...prev.filter((j) => j.id !== job.id)]);

      if (isJobActive(job)) {
        setSuccessMsg("Recipe synthesis started. Checking status automatically...");
      } else {
        await loadWorkspace(targetSessionId);
        await onUpdated();
      }
    } catch (err) {
      if (activeSessionRef.current !== targetSessionId) return;
      setError(err instanceof Error ? err.message : "Failed to start recipe synthesis.");
    } finally {
      if (activeSessionRef.current === targetSessionId) {
        setStarting(false);
      }
    }
  }

  async function handleFinalize() {
    if (!selectedRecipe || finalizing) return;
    const targetSessionId = sessionId;
    setFinalizing(true);
    setError(null);
    setSuccessMsg(null);

    try {
      const res = await api.finalizeRecipe(targetSessionId, selectedRecipe.id);
      if (activeSessionRef.current !== targetSessionId) return;

      setSelectedRecipe(res.recipe);
      setSelectedRecipeId(res.recipe.id);
      setVersions((prev) =>
        prev.map((v) => (v.id === res.recipe.id ? { ...v, status: res.recipe.status } : v))
      );
      setRetainedApproxInfo(res.retained_approximation_count);
      setShowFinalizeConfirm(false);
      setSuccessMsg(
        res.retained_approximation_count > 0
          ? `Recipe finalized. ${res.retained_approximation_count} approximate/estimated detail(s) remain clearly marked.`
          : "Recipe finalized."
      );
      await onUpdated();
    } catch (err) {
      if (activeSessionRef.current !== targetSessionId) return;
      setError(err instanceof Error ? err.message : "Failed to finalize recipe.");
    } finally {
      if (activeSessionRef.current === targetSessionId) {
        setFinalizing(false);
      }
    }
  }

  const handleClarificationsUpdated = useCallback(async () => {
    const targetSessionId = sessionId;
    try {
      await loadWorkspace(targetSessionId, selectedRecipeId);
      await onUpdated();
    } catch (err) {
      if (activeSessionRef.current !== targetSessionId) return;
      setError(err instanceof Error ? err.message : "Failed to refresh clarifications.");
    }
  }, [sessionId, selectedRecipeId, loadWorkspace, onUpdated]);

  const isLatestSelected = Boolean(
    selectedRecipe && latestVersion && selectedRecipe.id === latestVersion.id
  );
  const latestIsFinalized = latestVersion?.status === "finalized";

  return (
    <div className="space-y-6">
      {/* Control & Readiness Header */}
      <section
        aria-label="Recipe synthesis controls"
        className="space-y-4 rounded-2xl border border-stone-200 bg-white p-6 shadow-xs"
      >
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-1">
            <h2 className="flex items-center gap-2 text-base font-semibold text-stone-900">
              <ChefHat className="h-5 w-5 text-amber-600" />
              Recipe Synthesis Workspace
            </h2>
            <p className="text-xs text-stone-500">
              Combines transcripts, typed notes, audio notes, visual cues, and clarifications into
              a beginner-friendly recipe without inventing missing values.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {latestIsFinalized ? (
              <button
                type="button"
                disabled={starting || Boolean(activeJob) || !synthesisReady || !hasUsableSources}
                onClick={() => setShowForceConfirm(true)}
                className="inline-flex items-center gap-2 rounded-xl border border-amber-300 bg-amber-50 px-4 py-2 text-sm font-semibold text-amber-900 transition hover:bg-amber-100 disabled:cursor-not-allowed disabled:opacity-60"
              >
                <RefreshCw className="h-4 w-4" />
                Re-synthesize New Version
              </button>
            ) : (
              <button
                type="button"
                disabled={starting || Boolean(activeJob) || !synthesisReady || !hasUsableSources}
                onClick={() => void handleStartSynthesis(false)}
                className="inline-flex items-center gap-2 rounded-xl bg-amber-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-amber-700 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {starting || activeJob ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Sparkles className="h-4 w-4" />
                )}
                {versions.length > 0 ? "Re-synthesize Recipe" : "Generate Recipe"}
              </button>
            )}
          </div>
        </div>

        {/* Readiness Notices */}
        {config && !synthesisReady && (
          <div
            role="status"
            className="flex items-start gap-2.5 rounded-xl bg-amber-50 p-3.5 text-xs text-amber-900 ring-1 ring-amber-200"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
            <div className="space-y-1">
              <p className="font-semibold">Recipe synthesis is currently unavailable</p>
              <ul className="list-disc space-y-0.5 pl-4">
                {!config.strands_available && (
                  <li>Strands Agents SDK is not installed in the backend environment.</li>
                )}
                {!config.bedrock_model_configured && (
                  <li>
                    <code>BEDROCK_MODEL_ID</code> is not set in <code>backend/.env</code>.
                  </li>
                )}
                {config.bedrock_model_configured && !config.bedrock_ready && (
                  <li>AWS credentials are not configured on the backend for Amazon Bedrock.</li>
                )}
              </ul>
              <p className="text-amber-800">
                Existing recipes and clarifications remain available to view.
              </p>
            </div>
          </div>
        )}

        {synthesisReady && !hasUsableSources && (
          <div className="flex items-start gap-2.5 rounded-xl bg-stone-50 p-3.5 text-xs text-stone-700 ring-1 ring-stone-200">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-stone-500" />
            <p>
              Add at least one transcript, typed note, audio note, or video observation before
              generating a recipe.
            </p>
          </div>
        )}

        {/* Force Re-synthesis Confirmation */}
        {showForceConfirm && (
          <div className="space-y-3 rounded-xl border border-amber-300 bg-amber-50 p-4 text-xs text-amber-950">
            <p className="font-semibold">Generate a new draft over a finalized recipe?</p>
            <p>
              The existing finalized recipe (v{latestVersion?.version}) will be preserved in
              version history. A new draft version will be created using the latest evidence and
              clarifications.
            </p>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                disabled={starting}
                onClick={() => void handleStartSynthesis(true)}
                className="rounded-xl bg-amber-600 px-3 py-1.5 font-semibold text-white hover:bg-amber-700 disabled:opacity-60"
              >
                Confirm Re-synthesis
              </button>
              <button
                type="button"
                onClick={() => setShowForceConfirm(false)}
                className="rounded-xl border border-stone-300 bg-white px-3 py-1.5 font-semibold text-stone-700 hover:bg-stone-100"
              >
                Cancel
              </button>
            </div>
          </div>
        )}

        {/* Active / Latest Job Banner */}
        {activeJob && (
          <div
            role="status"
            className="flex items-center gap-3 rounded-xl bg-sky-50 px-4 py-3 text-sm text-sky-900 ring-1 ring-sky-200"
          >
            <Loader2 className="h-4 w-4 shrink-0 animate-spin text-sky-700" />
            <div>
              <p className="font-semibold">
                {activeJob.status === "queued"
                  ? "Synthesis job queued..."
                  : "Synthesizing recipe from session evidence..."}
              </p>
              <p className="text-xs text-sky-800">
                Validating ingredients, steps, cues, and provenance. This updates automatically.
              </p>
            </div>
          </div>
        )}

        {!activeJob && latestJob?.status === "failed" && !error && (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-xl bg-red-50 px-4 py-3 text-xs text-red-800 ring-1 ring-red-200"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <div>
              <p className="font-semibold">Most recent synthesis attempt failed</p>
              <p className="mt-0.5">{latestJob.error_message || "Unknown error."}</p>
            </div>
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-xl bg-red-50 px-4 py-3 text-xs text-red-800 ring-1 ring-red-200"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {successMsg && (
          <div
            role="status"
            className="flex items-center gap-2 rounded-xl bg-emerald-50 px-4 py-2.5 text-xs font-medium text-emerald-800 ring-1 ring-emerald-200"
          >
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>{successMsg}</span>
          </div>
        )}

        {/* Version Selector & Finalize Bar */}
        {versions.length > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-stone-100 pt-4">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 text-xs font-medium text-stone-600">
                <History className="h-3.5 w-3.5" />
                Versions:
              </span>
              {versions.map((ver, idx) => {
                const selected = ver.id === selectedRecipeId;
                return (
                  <button
                    key={ver.id}
                    type="button"
                    onClick={() => void handleSelectVersion(ver.id)}
                    className={`rounded-full px-3 py-1 text-xs font-semibold transition ring-1 ${
                      selected
                        ? "bg-amber-600 text-white ring-amber-600"
                        : "bg-stone-50 text-stone-700 ring-stone-200 hover:bg-stone-100"
                    }`}
                  >
                    v{ver.version}
                    {idx === 0 ? " (Latest)" : ""}
                    {ver.status === "finalized" ? " · Finalized" : ""}
                  </button>
                );
              })}
            </div>

            {selectedRecipe && selectedRecipe.status !== "finalized" && (
              <div className="flex flex-wrap items-center gap-2">
                {pendingCount > 0 && (
                  <span className="text-xs font-medium text-amber-800">
                    {pendingCount} pending clarification{pendingCount === 1 ? "" : "s"} must be
                    reviewed before finalizing
                  </span>
                )}
                <button
                  type="button"
                  disabled={finalizing || Boolean(activeJob) || pendingCount > 0}
                  onClick={() => setShowFinalizeConfirm(true)}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  Finalize Recipe
                </button>
              </div>
            )}
          </div>
        )}

        {/* Finalization Confirmation Panel */}
        {showFinalizeConfirm && selectedRecipe && (
          <div className="space-y-3 rounded-xl border border-emerald-300 bg-emerald-50/70 p-4 text-xs text-emerald-950">
            <p className="font-semibold">
              Finalize &ldquo;{selectedRecipe.title}&rdquo; (v{selectedRecipe.version})?
            </p>
            <ul className="list-disc space-y-1 pl-4 text-emerald-900">
              <li>
                Finalizing saves this version as your completed family recipe, but does{" "}
                <strong>not</strong> guarantee every detail is exact.
              </li>
              <li>
                Any accepted approximations (&ldquo;andaaz se&rdquo; / kept approximate) and
                documented uncertainties stay visibly marked.
              </li>
            </ul>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                disabled={finalizing}
                onClick={() => void handleFinalize()}
                className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3 py-1.5 font-semibold text-white hover:bg-emerald-700 disabled:opacity-60"
              >
                {finalizing && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                Confirm Finalize
              </button>
              <button
                type="button"
                onClick={() => setShowFinalizeConfirm(false)}
                className="rounded-xl border border-stone-300 bg-white px-3 py-1.5 font-semibold text-stone-700 hover:bg-stone-100"
              >
                Cancel
              </button>
            </div>
          </div>
        )}

        {retainedApproxInfo !== null && retainedApproxInfo > 0 && (
          <div className="rounded-xl bg-amber-50 px-4 py-2.5 text-xs text-amber-900 ring-1 ring-amber-200">
            Finalized recipe retains <strong>{retainedApproxInfo}</strong> approximate/estimated
            detail{retainedApproxInfo === 1 ? "" : "s"} marked visibly below.
          </div>
        )}
      </section>

      {loading ? (
        <div className="flex items-center justify-center rounded-2xl border border-stone-200 bg-white p-10 text-sm text-stone-500">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" />
          Loading recipe workspace...
        </div>
      ) : (
        <>
          {selectedRecipe ? (
            <RecipeView recipe={selectedRecipe} isLatest={isLatestSelected} />
          ) : (
            <section className="rounded-2xl border border-dashed border-stone-300 bg-white px-6 py-12 text-center">
              <ChefHat className="mx-auto mb-3 h-8 w-8 text-stone-400" />
              <p className="text-sm font-semibold text-stone-700">No recipe generated yet</p>
              <p className="mt-1 text-xs text-stone-500">
                When your transcripts, notes, or video observations are ready, click{" "}
                <strong>Generate Recipe</strong> above to build a structured, evidence-backed
                recipe.
              </p>
            </section>
          )}

          <ClarificationList
            sessionId={sessionId}
            items={clarifications}
            onUpdated={handleClarificationsUpdated}
          />
        </>
      )}
    </div>
  );
}
