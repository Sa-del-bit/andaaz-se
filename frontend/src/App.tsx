import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  ChefHat,
  CheckCircle2,
  Cloud,
  Eye,
  FileText,
  HardDrive,
  MessageSquarePlus,
  Mic,
  UploadCloud,
} from "lucide-react";
import { MediaAssetList } from "./components/MediaAssetList";
import { MediaRecorderPanel } from "./components/MediaRecorderPanel";
import { MediaUploadZone } from "./components/MediaUploadZone";
import { NotesPanel } from "./components/NotesPanel";
import { RecipePanel } from "./components/RecipePanel";
import { SessionSelector } from "./components/SessionSelector";
import { SourceProvenanceSummary } from "./components/SourceProvenanceSummary";
import { TranscriptPanel } from "./components/TranscriptPanel";
import { VideoAnalysisPanel } from "./components/VideoAnalysisPanel";
import { api } from "./services/api";
import type {
  ClarificationItem,
  ConfigReadinessResponse,
  CookingSession,
  HealthResponse,
  MediaAsset,
  SessionSourcesResponse,
  StorageMode,
} from "./types";

type WorkspaceTab = "capture" | "transcript" | "notes" | "video" | "recipe";

export default function App() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [config, setConfig] = useState<ConfigReadinessResponse | null>(null);
  const [backendError, setBackendError] = useState<string | null>(null);

  const [sessions, setSessions] = useState<CookingSession[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [sessionsLoading, setSessionsLoading] = useState(true);

  const [mediaAssets, setMediaAssets] = useState<MediaAsset[]>([]);
  const [mediaLoading, setMediaLoading] = useState(false);
  const [sources, setSources] = useState<SessionSourcesResponse | null>(null);
  const [clarifications, setClarifications] = useState<ClarificationItem[]>([]);

  const [workspaceTab, setWorkspaceTab] = useState<WorkspaceTab>("capture");
  const [captureTab, setCaptureTab] = useState<"upload" | "record">("upload");

  const activeSessionIdRef = useRef<string | null>(null);
  activeSessionIdRef.current = activeSessionId;
  const sessionLoadSeqRef = useRef(0);

  const storageMode: StorageMode = config?.storage_mode === "s3" ? "s3" : "local";

  const loadSessions = useCallback(async () => {
    setSessionsLoading(true);
    try {
      const list = await api.listSessions();
      setSessions(list);
      setBackendError(null);
      setActiveSessionId((prev) => {
        if (prev && list.some((s) => s.id === prev)) return prev;
        return list[0]?.id ?? null;
      });
    } catch (err) {
      setBackendError(err instanceof Error ? err.message : "Failed to load sessions.");
    } finally {
      setSessionsLoading(false);
    }
  }, []);

  const loadSessionData = useCallback(async (sessionId: string) => {
    const seq = ++sessionLoadSeqRef.current;
    setMediaLoading(true);
    try {
      const [items, sourceData, clarificationItems] = await Promise.all([
        api.listSessionMedia(sessionId),
        api.getSessionSources(sessionId),
        api.listClarifications(sessionId),
      ]);
      if (
        activeSessionIdRef.current !== sessionId ||
        sessionLoadSeqRef.current !== seq
      ) {
        return;
      }
      setMediaAssets(items);
      setSources(sourceData);
      setClarifications(clarificationItems);
      setBackendError(null);
    } catch (err) {
      if (
        activeSessionIdRef.current !== sessionId ||
        sessionLoadSeqRef.current !== seq
      ) {
        return;
      }
      setBackendError(err instanceof Error ? err.message : "Failed to load session data.");
    } finally {
      if (
        activeSessionIdRef.current === sessionId &&
        sessionLoadSeqRef.current === seq
      ) {
        setMediaLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    let active = true;

    async function bootstrap() {
      try {
        const [healthRes, configRes] = await Promise.all([
          api.getHealth(),
          api.getConfigReadiness(),
        ]);
        if (!active) return;
        setHealth(healthRes);
        setConfig(configRes);
        setBackendError(null);
        await loadSessions();
      } catch (err) {
        if (active) {
          setBackendError(err instanceof Error ? err.message : "Backend unreachable");
          setSessionsLoading(false);
        }
      }
    }

    void bootstrap();
    return () => {
      active = false;
    };
  }, [loadSessions]);

  useEffect(() => {
    setMediaAssets([]);
    setSources(null);
    setClarifications([]);
    if (!activeSessionId) {
      sessionLoadSeqRef.current += 1;
      setMediaLoading(false);
      return;
    }
    void loadSessionData(activeSessionId);
  }, [activeSessionId, loadSessionData]);

  const audioNoteMediaIds = useMemo(() => {
    const ids = new Set<string>();
    sources?.audio_notes.forEach((n) => {
      if (n.media_asset_id) ids.add(n.media_asset_id);
    });
    return ids;
  }, [sources]);

  async function handleCreateSession(title: string) {
    const created = await api.createSession(title);
    setSessions((prev) => [created, ...prev]);
    setActiveSessionId(created.id);
  }

  async function handleDeleteSession(sessionId: string) {
    await api.deleteSession(sessionId);
    sessionLoadSeqRef.current += 1;
    const remaining = await api.listSessions();
    setSessions(remaining);
    setBackendError(null);
    setActiveSessionId((prev) => {
      if (prev && prev !== sessionId && remaining.some((s) => s.id === prev)) {
        return prev;
      }
      return remaining[0]?.id ?? null;
    });
  }

  function handleMediaUploaded(asset: MediaAsset) {
    setMediaAssets((prev) => [asset, ...prev.filter((item) => item.id !== asset.id)]);
    if (activeSessionId) {
      void loadSessionData(activeSessionId);
    }
  }

  function handleMediaDeleted(mediaId: string) {
    setMediaAssets((prev) => prev.filter((item) => item.id !== mediaId));
    if (activeSessionId) {
      void loadSessionData(activeSessionId);
    }
  }

  const refreshActiveSession = useCallback(async () => {
    if (activeSessionId) {
      await loadSessionData(activeSessionId);
    }
  }, [activeSessionId, loadSessionData]);

  const hasUsableSources = useMemo(() => {
    if (
      clarifications.some((c) => c.status === "confirmed" || c.status === "kept_approx")
    ) {
      return true;
    }
    if (!sources) return false;
    return (
      sources.original_transcripts.length > 0 ||
      sources.audio_note_transcripts.length > 0 ||
      sources.visual_observations.length > 0 ||
      sources.typed_notes.some((n) => (n.content ?? "").trim().length > 0) ||
      sources.audio_notes.some((n) => (n.content ?? "").trim().length > 0)
    );
  }, [sources, clarifications]);

  const activeSession = sessions.find((s) => s.id === activeSessionId) ?? null;

  return (
    <div className="min-h-screen bg-stone-50 text-stone-900">
      <header className="border-b border-stone-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-6 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-amber-600 text-white">
              <ChefHat className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-lg font-semibold tracking-tight">Andaaz Se</h1>
              <p className="text-xs text-stone-500">Traditional Recipe Preservation Platform</p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {config && (
              <span
                className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-medium ring-1 ${
                  storageMode === "s3"
                    ? "bg-sky-50 text-sky-800 ring-sky-200"
                    : "bg-stone-100 text-stone-700 ring-stone-200"
                }`}
              >
                {storageMode === "s3" ? (
                  <Cloud className="h-3.5 w-3.5" />
                ) : (
                  <HardDrive className="h-3.5 w-3.5" />
                )}
                {storageMode === "s3" ? "Storage: Amazon S3" : "Storage: Local Dev Mode"}
              </span>
            )}
            <span className="rounded-full bg-amber-50 px-3 py-1 text-xs font-medium text-amber-800 ring-1 ring-amber-200">
              Phase 6: Demo Polish
            </span>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-6xl space-y-6 px-6 py-8">
        {backendError && (
          <div
            role="alert"
            className="flex items-start gap-3 rounded-2xl bg-red-50 p-4 text-sm text-red-800 ring-1 ring-red-200"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <div>
              <p className="font-medium">Backend communication issue</p>
              <p className="mt-1 text-xs text-red-700">
                Target: <code>{api.baseUrl}</code> — {backendError}
              </p>
            </div>
          </div>
        )}

        {health && config && (
          <section
            aria-label="Backend status"
            className="space-y-1.5 rounded-2xl border border-stone-200 bg-white px-5 py-3 text-xs text-stone-600 shadow-xs"
          >
            <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5">
              <span className="inline-flex items-center gap-1.5 font-medium text-emerald-700">
                <CheckCircle2 className="h-3.5 w-3.5" />
                API {health.status.toUpperCase()} ({health.database_backend})
              </span>
              <span>
                Region: <strong className="text-stone-800">{config.aws_region}</strong>
              </span>
              <span>
                Transcribe:{" "}
                <strong className={config.transcribe_ready ? "text-stone-800" : "text-amber-800"}>
                  {config.transcribe_ready
                    ? `Configured (${config.transcribe_language_code}, unverified live)`
                    : "Unavailable"}
                </strong>
              </span>
              <span>
                Bedrock:{" "}
                <strong className={config.bedrock_ready ? "text-stone-800" : "text-amber-800"}>
                  {config.bedrock_ready
                    ? "Configured (unverified live)"
                    : config.bedrock_model_configured
                      ? "Needs AWS creds"
                      : "Unconfigured"}
                </strong>
              </span>
              <span>
                Strands SDK:{" "}
                <strong className={config.strands_available ? "text-stone-800" : "text-red-700"}>
                  {config.strands_available ? "Installed" : "Missing"}
                </strong>
              </span>
            </div>
            {(!config.transcribe_ready || !config.bedrock_ready || !config.strands_available) && (
              <p className="text-[11px] text-stone-500">
                Live transcription, visual analysis, and recipe synthesis require AWS configuration
                in <code>backend/.env</code> (local capture, notes, frame extraction, and reviewing
                existing recipes still work without AWS).
              </p>
            )}
          </section>
        )}

        <SessionSelector
          sessions={sessions}
          activeSessionId={activeSessionId}
          loading={sessionsLoading}
          onSelect={setActiveSessionId}
          onCreate={handleCreateSession}
          onDelete={handleDeleteSession}
        />

        {activeSession ? (
          <>
            <SourceProvenanceSummary sources={sources} clarifications={clarifications} />

            {/* Workspace section tabs */}
            <nav
              aria-label="Session workspace views"
              className="inline-flex flex-wrap gap-1 rounded-2xl border border-stone-200 bg-white p-1.5 shadow-xs"
            >
              <button
                type="button"
                onClick={() => setWorkspaceTab("capture")}
                className={`inline-flex items-center gap-2 rounded-xl px-4 py-2 text-sm font-semibold transition ${
                  workspaceTab === "capture"
                    ? "bg-amber-600 text-white"
                    : "text-stone-600 hover:bg-stone-100 hover:text-stone-900"
                }`}
              >
                <UploadCloud className="h-4 w-4" />
                Capture Media
              </button>
              <button
                type="button"
                onClick={() => setWorkspaceTab("transcript")}
                className={`inline-flex items-center gap-2 rounded-xl px-4 py-2 text-sm font-semibold transition ${
                  workspaceTab === "transcript"
                    ? "bg-amber-600 text-white"
                    : "text-stone-600 hover:bg-stone-100 hover:text-stone-900"
                }`}
              >
                <FileText className="h-4 w-4" />
                Transcript
              </button>
              <button
                type="button"
                onClick={() => setWorkspaceTab("notes")}
                className={`inline-flex items-center gap-2 rounded-xl px-4 py-2 text-sm font-semibold transition ${
                  workspaceTab === "notes"
                    ? "bg-amber-600 text-white"
                    : "text-stone-600 hover:bg-stone-100 hover:text-stone-900"
                }`}
              >
                <MessageSquarePlus className="h-4 w-4" />
                Notes &amp; Context
              </button>
              <button
                type="button"
                onClick={() => setWorkspaceTab("video")}
                className={`inline-flex items-center gap-2 rounded-xl px-4 py-2 text-sm font-semibold transition ${
                  workspaceTab === "video"
                    ? "bg-amber-600 text-white"
                    : "text-stone-600 hover:bg-stone-100 hover:text-stone-900"
                }`}
              >
                <Eye className="h-4 w-4" />
                Video Analysis
              </button>
              <button
                type="button"
                onClick={() => setWorkspaceTab("recipe")}
                className={`inline-flex items-center gap-2 rounded-xl px-4 py-2 text-sm font-semibold transition ${
                  workspaceTab === "recipe"
                    ? "bg-amber-600 text-white"
                    : "text-stone-600 hover:bg-stone-100 hover:text-stone-900"
                }`}
              >
                <ChefHat className="h-4 w-4" />
                Recipe
              </button>
            </nav>

            {workspaceTab === "capture" && (
              <div className="grid gap-6 lg:grid-cols-12">
                <section
                  aria-label="Upload or record cooking media"
                  className="space-y-4 rounded-2xl border border-stone-200 bg-white p-6 shadow-xs lg:col-span-7"
                >
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <h2 className="text-base font-semibold text-stone-900">
                        Capture Cooking Media
                      </h2>
                      <p className="text-xs text-stone-500">
                        Adding original media to{" "}
                        <strong className="text-stone-700">{activeSession.title}</strong>
                      </p>
                    </div>

                    <div
                      role="tablist"
                      aria-label="Media input method"
                      className="inline-flex rounded-xl bg-stone-100 p-1"
                    >
                      <button
                        type="button"
                        role="tab"
                        aria-selected={captureTab === "upload"}
                        onClick={() => setCaptureTab("upload")}
                        className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                          captureTab === "upload"
                            ? "bg-white text-stone-900 shadow-xs"
                            : "text-stone-600 hover:text-stone-900"
                        }`}
                      >
                        <UploadCloud className="h-3.5 w-3.5" />
                        Upload File
                      </button>
                      <button
                        type="button"
                        role="tab"
                        aria-selected={captureTab === "record"}
                        onClick={() => setCaptureTab("record")}
                        className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                          captureTab === "record"
                            ? "bg-white text-stone-900 shadow-xs"
                            : "text-stone-600 hover:text-stone-900"
                        }`}
                      >
                        <Mic className="h-3.5 w-3.5" />
                        Record Now
                      </button>
                    </div>
                  </div>

                  {captureTab === "upload" ? (
                    <MediaUploadZone
                      key={activeSession.id}
                      sessionId={activeSession.id}
                      storageMode={storageMode}
                      onUploaded={handleMediaUploaded}
                    />
                  ) : (
                    <MediaRecorderPanel
                      key={activeSession.id}
                      sessionId={activeSession.id}
                      storageMode={storageMode}
                      onUploaded={handleMediaUploaded}
                    />
                  )}
                </section>

                <section
                  aria-label="Session media library"
                  className="space-y-4 rounded-2xl border border-stone-200 bg-white p-6 shadow-xs lg:col-span-5"
                >
                  <div className="flex items-center justify-between">
                    <h2 className="text-base font-semibold text-stone-900">Session Media</h2>
                    <span className="rounded-full bg-stone-100 px-2.5 py-0.5 text-xs font-medium text-stone-600">
                      {mediaAssets.length} {mediaAssets.length === 1 ? "file" : "files"}
                    </span>
                  </div>
                  <MediaAssetList
                    key={activeSession.id}
                    assets={mediaAssets}
                    loading={mediaLoading}
                    onDeleted={handleMediaDeleted}
                  />
                </section>
              </div>
            )}

            {workspaceTab === "transcript" && (
              <TranscriptPanel
                key={activeSession.id}
                sessionId={activeSession.id}
                config={config}
                mediaAssets={mediaAssets}
                jobs={sources?.transcription_jobs ?? []}
                segments={sources?.original_transcripts ?? []}
                audioNoteMediaIds={audioNoteMediaIds}
                onUpdated={refreshActiveSession}
              />
            )}

            {workspaceTab === "notes" && (
              <NotesPanel
                key={activeSession.id}
                sessionId={activeSession.id}
                config={config}
                typedNotes={sources?.typed_notes ?? []}
                audioNotes={sources?.audio_notes ?? []}
                jobs={sources?.transcription_jobs ?? []}
                onUpdated={refreshActiveSession}
              />
            )}

            {workspaceTab === "video" && (
              <VideoAnalysisPanel
                key={activeSession.id}
                sessionId={activeSession.id}
                config={config}
                mediaAssets={mediaAssets}
                audioNoteMediaIds={audioNoteMediaIds}
                onUpdated={refreshActiveSession}
              />
            )}

            {workspaceTab === "recipe" && (
              <RecipePanel
                key={activeSession.id}
                sessionId={activeSession.id}
                config={config}
                hasUsableSources={hasUsableSources}
                onUpdated={refreshActiveSession}
              />
            )}
          </>
        ) : (
          !sessionsLoading &&
          !backendError && (
            <section className="rounded-2xl border border-dashed border-stone-300 bg-white px-6 py-12 text-center">
              <p className="text-sm font-medium text-stone-700">
                Create a cooking session above to upload, transcribe, and preserve your first family
                recipe.
              </p>
            </section>
          )
        )}
      </main>
    </div>
  );
}
