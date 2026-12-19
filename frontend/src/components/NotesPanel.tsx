import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Loader2,
  MessageSquarePlus,
  Mic,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  Square,
  Trash2,
  UploadCloud,
  X,
} from "lucide-react";
import { useMediaRecorder } from "../hooks/useMediaRecorder";
import { api } from "../services/api";
import type {
  ConfigReadinessResponse,
  MediaDownloadUrlResponse,
  NoteTypeCategory,
  TranscriptionJob,
  UserNote,
} from "../types";
import { formatDuration, formatFileSize } from "../utils/media";

interface NotesPanelProps {
  sessionId: string;
  config: ConfigReadinessResponse | null;
  typedNotes: UserNote[];
  audioNotes: UserNote[];
  jobs: TranscriptionJob[];
  onUpdated: () => Promise<void>;
}

const NOTE_TYPES: Array<{ value: NoteTypeCategory; label: string }> = [
  { value: "ingredient", label: "Ingredient Detail" },
  { value: "tip", label: "Family Tip" },
  { value: "correction", label: "Correction / Clarification" },
  { value: "observation", label: "Cooking Observation" },
  { value: "general", label: "General Note" },
];

export function NotesPanel({
  sessionId,
  config,
  typedNotes,
  audioNotes,
  jobs,
  onUpdated,
}: NotesPanelProps) {
  const [composerTab, setComposerTab] = useState<"text" | "audio">("text");

  // Typed note state
  const [noteType, setNoteType] = useState<NoteTypeCategory>("tip");
  const [noteText, setNoteText] = useState("");
  const [savingText, setSavingText] = useState(false);

  // Audio note state (reusing Phase 2 useMediaRecorder!)
  const recorder = useMediaRecorder("audio");
  const [audioNoteType, setAudioNoteType] = useState<NoteTypeCategory>("observation");
  const [autoTranscribe, setAutoTranscribe] = useState(false);
  const [savingAudio, setSavingAudio] = useState(false);
  const [audioProgress, setAudioProgress] = useState(0);

  // Playback / action state
  const [preview, setPreview] = useState<MediaDownloadUrlResponse | null>(null);
  const [playingNoteId, setPlayingNoteId] = useState<string | null>(null);
  const [refreshingJobId, setRefreshingJobId] = useState<string | null>(null);
  const [transcribingNoteId, setTranscribingNoteId] = useState<string | null>(null);
  const [deletingNoteId, setDeletingNoteId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const mountedRef = useRef(true);
  const activeSessionRef = useRef(sessionId);
  activeSessionRef.current = sessionId;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const transcribeReady = Boolean(config?.transcribe_ready);
  const allNotes = [...typedNotes, ...audioNotes].sort((a, b) =>
    a.created_at < b.created_at ? 1 : -1
  );

  function jobForNote(note: UserNote): TranscriptionJob | undefined {
    if (note.transcription_job_id) {
      return jobs.find((j) => j.id === note.transcription_job_id);
    }
    if (note.media_asset_id) {
      return jobs.find((j) => j.media_asset_id === note.media_asset_id);
    }
    return undefined;
  }

  async function handleAddTypedNote(event: FormEvent) {
    event.preventDefault();
    const cleaned = noteText.trim();
    if (!cleaned) {
      setError("Enter a note before saving.");
      return;
    }
    const requestSessionId = sessionId;
    setError(null);
    setNotice(null);
    setSavingText(true);
    try {
      await api.createTypedNote(requestSessionId, {
        content: cleaned,
        note_type: noteType,
      });
      if (!mountedRef.current || activeSessionRef.current !== requestSessionId) return;
      setNoteText("");
      setNotice("Typed note saved with source provenance 'user_typed'.");
      await onUpdated();
    } catch (err) {
      if (!mountedRef.current || activeSessionRef.current !== requestSessionId) return;
      setError(err instanceof Error ? err.message : "Could not save typed note.");
    } finally {
      if (mountedRef.current && activeSessionRef.current === requestSessionId) {
        setSavingText(false);
      }
    }
  }

  async function handleSaveAudioNote() {
    const file = recorder.buildFile();
    if (!file || savingAudio) return;
    const requestSessionId = sessionId;
    setError(null);
    setNotice(null);
    setSavingAudio(true);
    setAudioProgress(0);
    try {
      const uploaded = await api.uploadSessionMedia(requestSessionId, file, (pct) => {
        if (mountedRef.current && activeSessionRef.current === requestSessionId) {
          setAudioProgress(pct);
        }
      });
      await api.createAudioNote(requestSessionId, {
        media_asset_id: uploaded.id,
        note_type: audioNoteType,
        start_transcription: transcribeReady && autoTranscribe,
      });
      if (!mountedRef.current || activeSessionRef.current !== requestSessionId) return;
      recorder.reset();
      setNotice(
        transcribeReady && autoTranscribe
          ? "Audio note saved and Amazon Transcribe job queued separately from original recording."
          : "Audio note saved separately from the original cooking recording."
      );
      await onUpdated();
    } catch (err) {
      if (!mountedRef.current || activeSessionRef.current !== requestSessionId) return;
      setError(err instanceof Error ? err.message : "Could not save audio note.");
      await onUpdated();
    } finally {
      if (mountedRef.current && activeSessionRef.current === requestSessionId) {
        setSavingAudio(false);
      }
    }
  }

  async function handlePlayAudioNote(note: UserNote) {
    if (!note.media_asset_id) return;
    const requestSessionId = sessionId;
    setError(null);
    setPlayingNoteId(note.id);
    try {
      const dl = await api.getMediaDownloadUrl(note.media_asset_id);
      if (!mountedRef.current || activeSessionRef.current !== requestSessionId) return;
      setPreview(dl);
    } catch (err) {
      if (!mountedRef.current || activeSessionRef.current !== requestSessionId) return;
      setError(err instanceof Error ? err.message : "Could not load audio note playback URL.");
    } finally {
      if (mountedRef.current && activeSessionRef.current === requestSessionId) {
        setPlayingNoteId(null);
      }
    }
  }

  async function handleTranscribeNote(note: UserNote) {
    if (!note.media_asset_id) return;
    const requestSessionId = sessionId;
    setError(null);
    setNotice(null);
    setTranscribingNoteId(note.id);
    try {
      await api.startTranscription(requestSessionId, note.media_asset_id, {
        source_type: "audio_note",
      });
      if (!mountedRef.current || activeSessionRef.current !== requestSessionId) return;
      setNotice("Audio note transcription job queued.");
      await onUpdated();
    } catch (err) {
      if (!mountedRef.current || activeSessionRef.current !== requestSessionId) return;
      setError(err instanceof Error ? err.message : "Could not transcribe audio note.");
    } finally {
      if (mountedRef.current && activeSessionRef.current === requestSessionId) {
        setTranscribingNoteId(null);
      }
    }
  }

  async function handleRefreshJob(job: TranscriptionJob) {
    const requestSessionId = sessionId;
    setError(null);
    setNotice(null);
    setRefreshingJobId(job.id);
    try {
      const updated = await api.refreshTranscriptionJob(job.id, requestSessionId);
      if (!mountedRef.current || activeSessionRef.current !== requestSessionId) return;
      if (updated.status === "completed") {
        setNotice("Audio note transcript updated without modifying the original transcript.");
      } else if (updated.status === "failed") {
        setError(updated.error_message || "Audio note transcription failed.");
      }
      await onUpdated();
    } catch (err) {
      if (!mountedRef.current || activeSessionRef.current !== requestSessionId) return;
      setError(err instanceof Error ? err.message : "Could not refresh transcription status.");
    } finally {
      if (mountedRef.current && activeSessionRef.current === requestSessionId) {
        setRefreshingJobId(null);
      }
    }
  }

  async function handleDeleteNote(note: UserNote) {
    const requestSessionId = sessionId;
    setError(null);
    setDeletingNoteId(note.id);
    try {
      await api.deleteNote(requestSessionId, note.id);
      if (!mountedRef.current || activeSessionRef.current !== requestSessionId) return;
      if (preview && note.media_asset_id && preview.media_id === note.media_asset_id) {
        setPreview(null);
      }
      await onUpdated();
    } catch (err) {
      if (!mountedRef.current || activeSessionRef.current !== requestSessionId) return;
      setError(err instanceof Error ? err.message : "Could not delete note.");
    } finally {
      if (mountedRef.current && activeSessionRef.current === requestSessionId) {
        setDeletingNoteId(null);
      }
    }
  }

  return (
    <div className="grid gap-6 lg:grid-cols-12">
      {/* Left: Add Typed or Audio Note */}
      <section className="space-y-4 rounded-2xl border border-stone-200 bg-white p-6 shadow-xs lg:col-span-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-stone-900">Add Family Context</h2>
            <p className="text-xs text-stone-500">
              Stored separately so conflicts with the original transcript are preserved.
            </p>
          </div>
          <div role="tablist" className="inline-flex rounded-xl bg-stone-100 p-1">
            <button
              type="button"
              role="tab"
              aria-selected={composerTab === "text"}
              onClick={() => setComposerTab("text")}
              className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-semibold transition ${
                composerTab === "text"
                  ? "bg-white text-stone-900 shadow-xs"
                  : "text-stone-600 hover:text-stone-900"
              }`}
            >
              <MessageSquarePlus className="h-3.5 w-3.5" />
              Typed
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={composerTab === "audio"}
              onClick={() => setComposerTab("audio")}
              className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-semibold transition ${
                composerTab === "audio"
                  ? "bg-white text-stone-900 shadow-xs"
                  : "text-stone-600 hover:text-stone-900"
              }`}
            >
              <Mic className="h-3.5 w-3.5" />
              Audio Note
            </button>
          </div>
        </div>

        {composerTab === "text" ? (
          <form onSubmit={handleAddTypedNote} className="space-y-3">
            <div className="space-y-1">
              <label htmlFor="note-type" className="text-xs font-medium text-stone-600">
                Note Category
              </label>
              <select
                id="note-type"
                value={noteType}
                onChange={(e) => setNoteType(e.target.value as NoteTypeCategory)}
                className="w-full rounded-xl border border-stone-300 bg-stone-50 px-3 py-2 text-sm text-stone-900 focus:border-amber-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-amber-500/20"
              >
                {NOTE_TYPES.map((t) => (
                  <option key={t.value} value={t.value}>
                    {t.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="space-y-1">
              <label htmlFor="note-content" className="text-xs font-medium text-stone-600">
                Details / Clarification
              </label>
              <textarea
                id="note-content"
                rows={4}
                value={noteText}
                onChange={(e) => setNoteText(e.target.value)}
                placeholder='e.g., "Grandmother usually adds three spoons of ghee, not two."'
                className="w-full rounded-xl border border-stone-300 bg-white px-3 py-2.5 text-sm text-stone-900 placeholder:text-stone-400 focus:border-amber-500 focus:outline-none focus:ring-2 focus:ring-amber-500/20"
              />
            </div>
            <button
              type="submit"
              disabled={savingText}
              className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-amber-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-amber-700 disabled:opacity-60"
            >
              {savingText ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <MessageSquarePlus className="h-4 w-4" />
              )}
              Save Typed Note
            </button>
          </form>
        ) : (
          <div className="space-y-3">
            <div className="space-y-1">
              <label htmlFor="audio-note-type" className="text-xs font-medium text-stone-600">
                Note Category
              </label>
              <select
                id="audio-note-type"
                value={audioNoteType}
                onChange={(e) => setAudioNoteType(e.target.value as NoteTypeCategory)}
                className="w-full rounded-xl border border-stone-300 bg-stone-50 px-3 py-2 text-sm text-stone-900 focus:border-amber-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-amber-500/20"
              >
                {NOTE_TYPES.map((t) => (
                  <option key={t.value} value={t.value}>
                    {t.label}
                  </option>
                ))}
              </select>
            </div>

            <div className="flex items-center justify-between rounded-xl border border-stone-200 bg-stone-50 px-4 py-3">
              <span className="font-mono text-sm font-semibold tabular-nums text-stone-800">
                {formatDuration(recorder.elapsedSec)}
              </span>
              <span className="text-xs capitalize text-stone-500">{recorder.status}</span>
            </div>

            {recorder.status === "stopped" && recorder.previewUrl && (
              <div className="space-y-2 rounded-xl border border-stone-200 bg-stone-50 p-3">
                <p className="text-xs text-stone-600">
                  Preview ({formatFileSize(recorder.recordedBlob?.size)})
                </p>
                <audio src={recorder.previewUrl} controls className="w-full" />
                {transcribeReady && (
                  <label className="flex items-center gap-2 pt-1 text-xs text-stone-700">
                    <input
                      type="checkbox"
                      checked={autoTranscribe}
                      onChange={(e) => setAutoTranscribe(e.target.checked)}
                      className="rounded border-stone-300 text-amber-600 focus:ring-amber-500"
                    />
                    Start Amazon Transcribe automatically after saving
                  </label>
                )}
              </div>
            )}

            <div className="flex flex-wrap gap-2">
              {(recorder.status === "idle" || recorder.status === "error") && (
                <button
                  type="button"
                  onClick={() => void recorder.start()}
                  className="inline-flex items-center gap-2 rounded-xl bg-red-600 px-4 py-2 text-xs font-semibold text-white hover:bg-red-700"
                >
                  <Mic className="h-3.5 w-3.5" />
                  Record Audio Note
                </button>
              )}
              {recorder.status === "recording" && (
                <>
                  {recorder.canPause && (
                    <button
                      type="button"
                      onClick={recorder.pause}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-stone-300 bg-white px-3 py-2 text-xs font-semibold text-stone-800"
                    >
                      <Pause className="h-3.5 w-3.5" />
                      Pause
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={recorder.stop}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-stone-900 px-3 py-2 text-xs font-semibold text-white"
                  >
                    <Square className="h-3.5 w-3.5" />
                    Stop
                  </button>
                </>
              )}
              {recorder.status === "paused" && (
                <>
                  {recorder.canPause && (
                    <button
                      type="button"
                      onClick={recorder.resume}
                      className="inline-flex items-center gap-1.5 rounded-xl bg-amber-600 px-3 py-2 text-xs font-semibold text-white"
                    >
                      <Play className="h-3.5 w-3.5" />
                      Resume
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={recorder.stop}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-stone-900 px-3 py-2 text-xs font-semibold text-white"
                  >
                    <Square className="h-3.5 w-3.5" />
                    Stop
                  </button>
                </>
              )}
              {recorder.status === "stopped" && (
                <>
                  <button
                    type="button"
                    disabled={savingAudio}
                    onClick={() => recorder.reset()}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-stone-300 bg-white px-3 py-2 text-xs font-semibold text-stone-800"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    Retake
                  </button>
                  <button
                    type="button"
                    disabled={savingAudio}
                    onClick={() => void handleSaveAudioNote()}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-amber-600 px-4 py-2 text-xs font-semibold text-white hover:bg-amber-700 disabled:opacity-60"
                  >
                    {savingAudio ? (
                      <>
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        Saving ({audioProgress}%)…
                      </>
                    ) : (
                      <>
                        <UploadCloud className="h-3.5 w-3.5" />
                        Save Audio Note
                      </>
                    )}
                  </button>
                </>
              )}
            </div>

            {recorder.error && (
              <p role="alert" className="text-xs text-red-700">
                {recorder.error}
              </p>
            )}
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-xl bg-red-50 p-3 text-xs text-red-800 ring-1 ring-red-200"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {notice && (
          <div
            role="status"
            className="flex items-start gap-2 rounded-xl bg-emerald-50 p-3 text-xs text-emerald-800 ring-1 ring-emerald-200"
          >
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{notice}</span>
          </div>
        )}
      </section>

      {/* Right: Saved Notes with Source Provenance */}
      <section className="space-y-4 rounded-2xl border border-stone-200 bg-white p-6 shadow-xs lg:col-span-7">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-stone-900">Saved Notes &amp; Audio Notes</h2>
          <span className="rounded-full bg-stone-100 px-2.5 py-0.5 text-xs font-medium text-stone-600">
            {allNotes.length} {allNotes.length === 1 ? "note" : "notes"}
          </span>
        </div>

        {preview && (
          <div className="rounded-xl border border-indigo-200 bg-indigo-50/50 p-3.5">
            <div className="mb-2 flex items-center justify-between gap-2">
              <p className="truncate text-xs font-semibold text-stone-800">
                Audio Note: {preview.file_name}
              </p>
              <button
                type="button"
                onClick={() => setPreview(null)}
                aria-label="Close audio note player"
                className="rounded p-1 text-stone-500 hover:bg-indigo-100"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
            <audio src={preview.url} controls className="w-full" />
          </div>
        )}

        {allNotes.length === 0 ? (
          <p className="rounded-xl border border-dashed border-stone-200 bg-stone-50 px-4 py-10 text-center text-sm text-stone-500">
            No user notes added yet. Capture extra family tips, quantities, or corrections without
            overwriting the original cooking transcript.
          </p>
        ) : (
          <ul className="space-y-3">
            {allNotes.map((note) => {
              const isAudio = note.input_type === "audio";
              const job = isAudio ? jobForNote(note) : undefined;
              const isActiveJob = job?.status === "queued" || job?.status === "in_progress";

              return (
                <li
                  key={note.id}
                  className="rounded-xl border border-stone-200 bg-stone-50/60 p-4"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span
                        className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ${
                          isAudio
                            ? "bg-indigo-50 text-indigo-800 ring-indigo-200"
                            : "bg-emerald-50 text-emerald-800 ring-emerald-200"
                        }`}
                      >
                        {isAudio ? (
                          <Mic className="h-3 w-3" />
                        ) : (
                          <MessageSquarePlus className="h-3 w-3" />
                        )}
                        {isAudio ? "User Audio Note" : "User Typed Note"}
                      </span>
                      {note.note_type && (
                        <span className="rounded-full bg-white px-2 py-0.5 text-[11px] font-medium capitalize text-stone-600 ring-1 ring-stone-200">
                          {note.note_type}
                        </span>
                      )}
                      {job && (
                        <span className="rounded-full bg-stone-200/70 px-2 py-0.5 text-[11px] font-medium capitalize text-stone-700">
                          Transcribe: {job.status.replace("_", " ")}
                        </span>
                      )}
                    </div>

                    <span className="text-[11px] text-stone-500">
                      {new Date(note.created_at).toLocaleString()}
                    </span>
                  </div>

                  <p className="mt-2.5 text-sm leading-relaxed text-stone-900">
                    {note.content || (
                      <span className="italic text-stone-500">
                        Audio preserved — not transcribed yet.
                      </span>
                    )}
                  </p>

                  {job?.status === "failed" && job.error_message && (
                    <p className="mt-1.5 text-xs text-red-700">{job.error_message}</p>
                  )}

                  <div className="mt-3 flex flex-wrap items-center gap-2">
                    {isAudio && note.media_asset_id && (
                      <button
                        type="button"
                        disabled={playingNoteId === note.id}
                        onClick={() => void handlePlayAudioNote(note)}
                        className="inline-flex items-center gap-1 rounded-lg border border-stone-300 bg-white px-2.5 py-1 text-xs font-semibold text-stone-700 hover:bg-stone-50 disabled:opacity-50"
                      >
                        {playingNoteId === note.id ? (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        ) : (
                          <Play className="h-3 w-3" />
                        )}
                        Play Audio
                      </button>
                    )}

                    {isAudio && note.media_asset_id && !job && transcribeReady && (
                      <button
                        type="button"
                        disabled={transcribingNoteId === note.id}
                        onClick={() => void handleTranscribeNote(note)}
                        className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                      >
                        {transcribingNoteId === note.id && (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        )}
                        Transcribe Note
                      </button>
                    )}

                    {isActiveJob && job && (
                      <button
                        type="button"
                        disabled={refreshingJobId === job.id}
                        onClick={() => void handleRefreshJob(job)}
                        className="inline-flex items-center gap-1 rounded-lg border border-stone-300 bg-white px-2.5 py-1 text-xs font-semibold text-stone-700 hover:bg-stone-50 disabled:opacity-50"
                      >
                        {refreshingJobId === job.id ? (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        ) : (
                          <RefreshCw className="h-3 w-3" />
                        )}
                        Refresh Status
                      </button>
                    )}

                    <button
                      type="button"
                      disabled={deletingNoteId === note.id}
                      onClick={() => void handleDeleteNote(note)}
                      aria-label="Delete note"
                      className="ml-auto inline-flex items-center gap-1 rounded-lg border border-red-200 bg-white px-2.5 py-1 text-xs font-semibold text-red-700 hover:bg-red-50 disabled:opacity-50"
                    >
                      {deletingNoteId === note.id ? (
                        <Loader2 className="h-3 w-3 animate-spin" />
                      ) : (
                        <Trash2 className="h-3 w-3" />
                      )}
                      Delete
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}
