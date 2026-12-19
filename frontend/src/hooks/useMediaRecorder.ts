import { useCallback, useEffect, useRef, useState } from "react";
import { mimeTypeToExtension } from "../utils/media";

export type RecordingMode = "audio" | "video";
export type RecorderStatus =
  | "idle"
  | "requesting"
  | "recording"
  | "paused"
  | "stopped"
  | "error";

const AUDIO_MIME_CANDIDATES = [
  "audio/webm;codecs=opus",
  "audio/webm",
  "audio/mp4",
  "audio/wav",
];

const VIDEO_MIME_CANDIDATES = [
  "video/webm;codecs=vp9,opus",
  "video/webm;codecs=vp8,opus",
  "video/webm",
  "video/mp4",
];

function pickSupportedMimeType(mode: RecordingMode): string | undefined {
  if (typeof window === "undefined" || typeof window.MediaRecorder === "undefined") {
    return undefined;
  }
  const candidates = mode === "audio" ? AUDIO_MIME_CANDIDATES : VIDEO_MIME_CANDIDATES;
  for (const candidate of candidates) {
    if (window.MediaRecorder.isTypeSupported(candidate)) {
      return candidate;
    }
  }
  return undefined;
}

function mapMediaError(err: unknown, mode: RecordingMode): string {
  const deviceLabel = mode === "audio" ? "microphone" : "camera and microphone";
  if (err instanceof DOMException) {
    if (err.name === "NotAllowedError" || err.name === "PermissionDeniedError") {
      return `Permission denied for ${deviceLabel}. Allow access in your browser site settings and try again.`;
    }
    if (err.name === "NotFoundError" || err.name === "DevicesNotFoundError") {
      return `No ${deviceLabel} was detected on this device.`;
    }
    if (err.name === "NotReadableError" || err.name === "TrackStartError") {
      return `Your ${deviceLabel} is currently in use by another application.`;
    }
    if (err.name === "OverconstrainedError") {
      return `Requested ${deviceLabel} settings are not supported by your device.`;
    }
    if (err.name === "NotSupportedError") {
      return "This browser does not support the selected recording format.";
    }
  }
  if (err instanceof Error) {
    return err.message;
  }
  return `Unable to start ${mode} recording.`;
}

export function useMediaRecorder(mode: RecordingMode) {
  const [status, setStatus] = useState<RecorderStatus>("idle");
  const [elapsedSec, setElapsedSec] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [recordedBlob, setRecordedBlob] = useState<Blob | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [mimeType, setMimeType] = useState<string>("");
  const [liveStream, setLiveStream] = useState<MediaStream | null>(null);
  const [canPause, setCanPause] = useState(false);

  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const timerRef = useRef<number | null>(null);
  const previewUrlRef = useRef<string | null>(null);

  const stopTimer = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const startTimer = useCallback(() => {
    stopTimer();
    timerRef.current = window.setInterval(() => {
      setElapsedSec((prev) => prev + 1);
    }, 1000);
  }, [stopTimer]);

  const releaseStream = useCallback(() => {
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    }
    setLiveStream(null);
  }, []);

  const replacePreviewUrl = useCallback((nextUrl: string | null) => {
    if (previewUrlRef.current && previewUrlRef.current !== nextUrl) {
      URL.revokeObjectURL(previewUrlRef.current);
    }
    previewUrlRef.current = nextUrl;
    setPreviewUrl(nextUrl);
  }, []);

  const reset = useCallback(() => {
    stopTimer();
    if (recorderRef.current && recorderRef.current.state !== "inactive") {
      recorderRef.current.ondataavailable = null;
      recorderRef.current.onstop = null;
      recorderRef.current.stop();
    }
    recorderRef.current = null;
    releaseStream();
    chunksRef.current = [];
    replacePreviewUrl(null);
    setRecordedBlob(null);
    setMimeType("");
    setElapsedSec(0);
    setError(null);
    setStatus("idle");
  }, [releaseStream, replacePreviewUrl, stopTimer]);

  // Cleanup when switching modes or unmounting
  useEffect(() => {
    reset();
    return () => {
      stopTimer();
      if (recorderRef.current && recorderRef.current.state !== "inactive") {
        recorderRef.current.ondataavailable = null;
        recorderRef.current.onstop = null;
        recorderRef.current.stop();
      }
      if (streamRef.current) {
        streamRef.current.getTracks().forEach((track) => track.stop());
        streamRef.current = null;
      }
      if (previewUrlRef.current) {
        URL.revokeObjectURL(previewUrlRef.current);
        previewUrlRef.current = null;
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode]);

  const start = useCallback(async () => {
    setError(null);
    if (
      typeof window === "undefined" ||
      typeof navigator === "undefined" ||
      !navigator.mediaDevices?.getUserMedia ||
      typeof window.MediaRecorder === "undefined"
    ) {
      setStatus("error");
      setError(
        "In-browser recording is not supported in this browser. Please upload an audio or video file instead."
      );
      return;
    }

    replacePreviewUrl(null);
    setRecordedBlob(null);
    setElapsedSec(0);
    chunksRef.current = [];
    setStatus("requesting");

    try {
      const constraints: MediaStreamConstraints =
        mode === "audio"
          ? { audio: true }
          : { audio: true, video: { facingMode: "user" } };

      const stream = await navigator.mediaDevices.getUserMedia(constraints);
      streamRef.current = stream;
      setLiveStream(stream);

      const chosenMime = pickSupportedMimeType(mode);
      const options: MediaRecorderOptions | undefined = chosenMime
        ? { mimeType: chosenMime }
        : undefined;

      const recorder = new MediaRecorder(stream, options);
      recorderRef.current = recorder;
      setCanPause(typeof recorder.pause === "function" && typeof recorder.resume === "function");

      recorder.ondataavailable = (event: BlobEvent) => {
        if (event.data && event.data.size > 0) {
          chunksRef.current.push(event.data);
        }
      };

      recorder.onerror = () => {
        stopTimer();
        releaseStream();
        setStatus("error");
        setError("An unexpected error occurred while recording media.");
      };

      recorder.onstop = () => {
        stopTimer();
        const finalMime =
          recorder.mimeType || chosenMime || (mode === "audio" ? "audio/webm" : "video/webm");
        const blob = new Blob(chunksRef.current, { type: finalMime });
        releaseStream();
        if (blob.size === 0) {
          setStatus("error");
          setError("No media data was captured. Please try recording again.");
          return;
        }
        const url = URL.createObjectURL(blob);
        setMimeType(finalMime);
        setRecordedBlob(blob);
        replacePreviewUrl(url);
        setStatus("stopped");
      };

      recorder.start(250);
      setStatus("recording");
      startTimer();
    } catch (err) {
      releaseStream();
      stopTimer();
      setStatus("error");
      setError(mapMediaError(err, mode));
    }
  }, [mode, releaseStream, replacePreviewUrl, startTimer, stopTimer]);

  const pause = useCallback(() => {
    const recorder = recorderRef.current;
    if (recorder && recorder.state === "recording" && canPause) {
      recorder.pause();
      stopTimer();
      setStatus("paused");
    }
  }, [canPause, stopTimer]);

  const resume = useCallback(() => {
    const recorder = recorderRef.current;
    if (recorder && recorder.state === "paused" && canPause) {
      recorder.resume();
      startTimer();
      setStatus("recording");
    }
  }, [canPause, startTimer]);

  const stop = useCallback(() => {
    const recorder = recorderRef.current;
    if (recorder && (recorder.state === "recording" || recorder.state === "paused")) {
      recorder.stop();
    }
  }, []);

  const buildFile = useCallback((): File | null => {
    if (!recordedBlob) return null;
    const ext = mimeTypeToExtension(mimeType || recordedBlob.type, mode);
    const stamp = new Date().toISOString().replace(/[:.]/g, "-");
    const fileName = `andaaz-se-${mode}-${stamp}.${ext}`;
    return new File([recordedBlob], fileName, {
      type: mimeType || recordedBlob.type || `${mode}/webm`,
    });
  }, [mimeType, mode, recordedBlob]);

  return {
    status,
    elapsedSec,
    error,
    recordedBlob,
    previewUrl,
    mimeType,
    liveStream,
    canPause,
    start,
    pause,
    resume,
    stop,
    reset,
    buildFile,
  };
}
