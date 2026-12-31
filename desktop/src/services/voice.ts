// Voice input: capture the microphone, transcribe through the backend.
//
// Audio goes to /voice/transcribe. Provider selection is governed by the backend's speech
// permission and configuration. The hook is shared by the chat
// composer and the dot panel so both surfaces behave identically.
//
// Two decisions worth their comments: the microphone is asked for raw (no echo cancellation, no
// noise suppression, no auto gain — Whisper hears a room better than the browser's filters, which
// blur words), and a recording shorter than MIN_RECORDING_MS is dropped as a slip of the key
// rather than sent to the model to be turned into nonsense.

import { useCallback, useEffect, useRef, useState } from "react";
import { signalMicrophone } from "./microphoneSignal";
import { authHeader, getBaseUrl } from "./api";

export type TranscribeStatus = {
  ready: boolean;
  state: string;
  model: string;
  ffmpeg: boolean;
  detail?: string;
  fix?: string;
};

/** Shorter than this was a tap, not something said. */
const MIN_RECORDING_MS = 400;
/**
 * No transcription may spin forever. Warm, a turn takes seconds; the one exception is the first
 * run ever on a machine, which downloads the local speech model (~484 MB) before it can answer.
 * Past this ceiling the user gets that sentence instead of an endless "Writing it down…".
 */
const TRANSCRIBE_TIMEOUT_MS = 120_000;
const TRANSCRIBE_TIMEOUT_ERROR =
  "Transcription timed out. The first run on a machine downloads the local speech model (~484 MB) — give it a minute and try again.";
/** Bars in the waveform. */
const BARS = 24;
/** How often the waveform samples the level, in milliseconds. */
const LEVEL_MS = 80;

export async function transcribeStatus(): Promise<TranscribeStatus> {
  try {
    const response = await fetch(`${getBaseUrl()}/voice/transcribe/status`, { headers: authHeader() });
    if (!response.ok) throw new Error("status unavailable");
    return (await response.json()) as TranscribeStatus;
  } catch {
    return {
      ready: false,
      state: "unreachable",
      model: "Systran/faster-whisper-small",
      ffmpeg: false,
      detail: "Backend unreachable",
      fix: "Start the Dobot backend to enable voice input.",
    };
  }
}

export async function transcribeAudio(blob: Blob, controller = new AbortController()): Promise<{ text: string; error?: string }> {
  const form = new FormData();
  const extension = blob.type.includes("webm")
    ? "webm"
    : blob.type.includes("ogg")
      ? "ogg"
      : blob.type.includes("mp4")
        ? "m4a"
        : "wav";
  form.append("file", blob, `recording.${extension}`);
  let response: Response;
  const timer = window.setTimeout(() => controller.abort(), TRANSCRIBE_TIMEOUT_MS);
  try {
    response = await fetch(`${getBaseUrl()}/voice/transcribe`, {
      method: "POST",
      body: form,
      headers: authHeader(),
      signal: controller.signal,
    });
  } catch {
    // An abort is a timeout, not a lost backend — the message must say which one happened.
    return {
      text: "",
      error: controller.signal.aborted
        ? TRANSCRIBE_TIMEOUT_ERROR
        : "The Dobot backend is not reachable, so the recording could not be transcribed.",
    };
  } finally {
    window.clearTimeout(timer);
  }
  const body = (await response.json().catch(() => ({}))) as {
    text?: string;
    error?: string | { message?: string };
    detail?: { message?: string; code?: string } | string;
  };
  if (!response.ok) {
    const detail =
      typeof body.detail === "string"
        ? body.detail
        : body.detail?.message;
    const error = typeof body.error === "string" ? body.error : body.error?.message;
    return {
      text: "",
      error:
        detail ||
        error ||
        (response.status === 409
          ? "Voice transcription is not ready. Install the voice extra or wait for the local model to load."
          : `Transcription failed (HTTP ${response.status})`),
    };
  }
  return {
    text: String(body.text ?? ""),
    error: typeof body.error === "string" ? body.error : body.error?.message,
  };
}

export type VoiceInputState = {
  /** "recording" while the mic is live, "processing" while the backend transcribes. */
  phase: "idle" | "recording" | "processing";
  error: string;
  /** How loud it is now, 0 to 1, and the last few — for the waveform in the composer. */
  levels: number[];
  isActive: () => boolean;
  start: () => Promise<void>;
  stop: () => void;
  /** Abandon the recording without transcribing — Esc, or the shell saying stop after a cancel. */
  cancel: () => void;
};

/**
 * Mic capture → local transcription → onText(text).
 *
 * `onEnd` fires once per recording session however it ended (transcribed, too short to be words,
 * cancelled, or failed): the push-to-talk chord needs to know the microphone is free again.
 *
 * Errors are delivered through the state's `error` field (throwing inside MediaRecorder's onstop
 * handler would vanish — nobody awaits that callback), and through a rejected promise from start()
 * for permission problems, which happen synchronously enough to matter.
 */
export function useVoiceInput(onText: (text: string) => void, onEnd?: () => void): VoiceInputState {
  const [phase, setPhase] = useState<"idle" | "recording" | "processing">("idle");
  const [error, setError] = useState("");
  const [levels, setLevels] = useState<number[]>(() => Array(BARS).fill(0));
  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const clearSignal = useRef<(() => void) | null>(null);
  const contextRef = useRef<AudioContext | null>(null);
  const levelTimerRef = useRef<number | null>(null);
  // Identity spans the permission prompt, recorder callbacks and transcription. A stale
  // callback must never touch the tracks, draft or hotkey state of a later session.
  const sessionRef = useRef<AbortController | null>(null);
  const pendingRef = useRef(false);
  const isActive = useCallback(() => sessionRef.current !== null, []);
  // The recorder's callbacks fire long after start() returned; they must see the latest handlers,
  // not the ones that happened to be mounted when the recording began.
  const onTextRef = useRef(onText);
  const onEndRef = useRef(onEnd);
  onTextRef.current = onText;
  onEndRef.current = onEnd;

  const cleanup = useCallback(() => {
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    clearSignal.current?.();
    clearSignal.current = null;
    recorderRef.current = null;
    if (levelTimerRef.current !== null) {
      window.clearInterval(levelTimerRef.current);
      levelTimerRef.current = null;
    }
    const context = contextRef.current;
    contextRef.current = null;
    if (context) void context.close().catch(() => {});
    setLevels(Array(BARS).fill(0));
  }, []);

  const finish = useCallback(() => {
    pendingRef.current = false;
    sessionRef.current = null;
    onEndRef.current?.();
  }, []);

  const start = useCallback(async () => {
    if (sessionRef.current) return;
    const session = new AbortController();
    sessionRef.current = session;
    setError("");
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setError("This environment has no microphone access. Use the desktop app or a secure browser context.");
      finish();
      return;
    }
    try {
      // Allow Escape/stop to cancel even while the permission prompt is pending.
      pendingRef.current = true;
      setPhase("recording");
      // Raw audio: Whisper was trained on what microphones actually hear, not on what a browser
      // thinks a clean voice looks like. (Perry's pet and OpenWhispr record this way too.)
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: false,
          noiseSuppression: false,
          autoGainControl: false,
        },
      });
      if (sessionRef.current !== session) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      pendingRef.current = false;
      streamRef.current = stream;
      const startedAt = Date.now();
      const recorder = new MediaRecorder(stream);
      recorderRef.current = recorder;
      const chunks: BlobPart[] = [];
      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) chunks.push(event.data);
      };
      recorder.onstop = async () => {
        if (sessionRef.current !== session) return;
        const mimeType = recorder.mimeType || "audio/webm";
        const elapsed = Date.now() - startedAt;
        cleanup();
        if (elapsed < MIN_RECORDING_MS) {
          setPhase("idle");
          finish();
          return;
        }
        const blob = new Blob(chunks, { type: mimeType });
        if (blob.size === 0) {
          setPhase("idle");
          setError("The recording was empty — check that the right microphone is selected.");
          finish();
          return;
        }
        setPhase("processing");
        const { text, error: transcribeError } = await transcribeAudio(blob, session);
        if (sessionRef.current !== session) return;
        setPhase("idle");
        if (transcribeError) {
          setError(transcribeError);
          finish();
          return;
        }
        if (text) onTextRef.current(text);
        finish();
      };
      recorder.onerror = () => {
        if (sessionRef.current !== session) return;
        cleanup();
        setPhase("idle");
        setError("Recording failed unexpectedly.");
        finish();
      };
      // The waveform: how loud, every LEVEL_MS.
      const context = new AudioContext();
      contextRef.current = context;
      const analyser = context.createAnalyser();
      analyser.fftSize = 512;
      context.createMediaStreamSource(stream).connect(analyser);
      const wave = new Uint8Array(analyser.fftSize);
      levelTimerRef.current = window.setInterval(() => {
        analyser.getByteTimeDomainData(wave);
        let sum = 0;
        for (const value of wave) sum += ((value - 128) / 128) ** 2;
        const level = Math.min(1, Math.sqrt(sum / wave.length) * 4);
        setLevels((previous) => [...previous.slice(1), level]);
      }, LEVEL_MS);

      recorder.start(250);
      clearSignal.current = signalMicrophone(stream);
    } catch (exc) {
      if (sessionRef.current !== session) return;
      cleanup();
      setPhase("idle");
      const message = exc instanceof Error ? exc.message : String(exc);
      setError(
        message.includes("Permission") || message.includes("denied")
          ? "Microphone permission was denied. Allow it in your system or browser settings."
          : message,
      );
      finish();
    }
  }, [cleanup, finish]);

  const cancel = useCallback(() => {
    const session = sessionRef.current;
    if (!session) return;
    sessionRef.current = null;
    session.abort();
    const recorder = recorderRef.current;
    if (recorder && recorder.state !== "inactive") recorder.stop();
    cleanup();
    setPhase("idle");
    finish();
  }, [cleanup, finish]);

  const stop = useCallback(() => {
    const recorder = recorderRef.current;
    if (recorder && recorder.state !== "inactive") {
      recorder.stop(); // onstop handles cleanup + transcription
    } else if (pendingRef.current) {
      cancel();
    }
  }, [cancel]);

  useEffect(() => cancel, [cancel]);

  return { phase, error, levels, isActive, start, stop, cancel };
}
