// The compact panel: ask, watch the plan, approve, done. Small on purpose — it sits next to whatever
// the user is already doing rather than replacing it.
//
// It is also the voice surface: the talk chord (Ctrl+Shift+Space) always comes here, because only
// one window can hold the microphone. Press and the panel is already up and listening, let go and
// what was said is sent; the mic button in the composer is the slower, editable version of the same
// thing.

import { useCallback, useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { ApprovalCard } from "./ApprovalCard";
import { CallView } from "./CallView";
import { IconChat, IconCrop, IconFile, IconMic } from "./Icons";
import { PlanView } from "./PlanView";
import { statusLabel } from "./DobotDot";
import { native } from "../services/native";
import { previewDataUrl } from "../services/screen";
import { useVoiceInput } from "../services/voice";
import { useDobot } from "../store/dobotStore";

export function ChatPanel({ onDismiss, initialCall = false }: {
  onDismiss?: () => void;
  initialCall?: boolean;
} = {}) {
  const messages = useDobot((state) => state.messages);
  const approvals = useDobot((state) => state.approvals);
  const dotStatus = useDobot((state) => state.dotStatus);
  const connected = useDobot((state) => state.connected);
  const connectionDetail = useDobot((state) => state.connectionDetail);
  const shadowMode = useDobot((state) => state.shadowMode);
  const selection = useDobot((state) => state.selection);
  const lastError = useDobot((state) => state.lastError);
  const send = useDobot((state) => state.send);
  const captureScreen = useDobot((state) => state.captureScreen);
  const clearSelection = useDobot((state) => state.clearSelection);
  const setShadowMode = useDobot((state) => state.setShadowMode);
  const kill = useDobot((state) => state.kill);
  const capturing = useDobot((state) => state.capturing);
  const setCapturing = useDobot((state) => state.setCapturing);
  const captureActiveWindow = useDobot((state) => state.captureActiveWindow);
  const dotDetail = useDobot((state) => state.dotDetail);
  const working = useDobot((state) => state.busy) || dotStatus === "THINKING" || dotStatus === "EXECUTING";

  const [draft, setDraft] = useState("");
  const [useScreen, setUseScreen] = useState(true);
  const bodyRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  // The dialog appearing (the dot's double click, the hotkey) or a snip landing is the user asking
  // to type: put the cursor in the box, whether the window just showed or the picture just arrived.
  useEffect(() => {
    const focus = () => { if (!document.hidden) inputRef.current?.focus(); };
    document.addEventListener("visibilitychange", focus);
    window.addEventListener("focus", focus);
    return () => {
      document.removeEventListener("visibilitychange", focus);
      window.removeEventListener("focus", focus);
    };
  }, []);
  useEffect(() => {
    if (selection) inputRef.current?.focus();
  }, [selection]);
  /** Always the words in the box now: a recording's callbacks land later than this render. */
  const draftRef = useRef(draft);
  draftRef.current = draft;
  /** Whether the recording came from the talk chord, which sends rather than filling the box. */
  const hotkeyVoice = useRef(false);

  const voice = useVoiceInput(
    (text) => {
      if (hotkeyVoice.current) {
        hotkeyVoice.current = false;
        const base = draftRef.current.trim();
        const message = base ? `${base} ${text}` : text;
        if (message) {
          void send(message, { shadow: shadowMode, useSelection: useScreen && Boolean(selection) });
          return;
        }
      }
      setDraft((current) => (current ? `${current} ${text}` : text));
    },
    () => {
      // However it ended — transcribed, too short to be words, cancelled, mic refused — the
      // chord's session is over, and the shell must be told so the next press starts fresh.
      hotkeyVoice.current = false;
      void native.voiceDone();
    },
  );

  const { start, stop, cancel, isActive } = voice;
  const [callMode, setCallMode] = useState(initialCall);
  const inCall = useRef(initialCall);
  const ignoreInitialChord = useRef(false);

  const endCall = useCallback(() => {
    inCall.current = false;
    setCallMode(false); // CallView's unmount ends the socket and audio graph.
    void native.setVoiceSurface(false);
  }, []);

  const stopVoice = useCallback(() => {
    ignoreInitialChord.current = true;
    cancel();
    if (inCall.current) endCall();
  }, [cancel, endCall]);

  const dismiss = useCallback(() => {
    stopVoice();
    if (onDismiss) onDismiss();
    else void native.hidePanel();
  }, [onDismiss, stopVoice]);

  // Native windows stay mounted when hidden. Register dismissal before any voice
  // commands, and retire listeners even when registration outlives this mount.
  useEffect(() => {
    let disposed = false;
    const subscriptions: (() => void)[] = [];
    const register = (unlisten: (() => void) | null) => {
      if (!unlisten) return;
      if (disposed) unlisten();
      else subscriptions.push(unlisten);
    };
    const beginChord = () => {
      if (inCall.current || isActive()) {
        // A hotkey must never convert editable dictation into an automatic send.
        if (!hotkeyVoice.current) void native.voiceDone();
        return;
      }
      hotkeyVoice.current = true;
      void start();
    };
    void native.onPanelDismissed(() => {
      // Do not defer the call's unmount to a later render in a hidden WebView.
      if (!disposed) flushSync(stopVoice);
    }).then(register);
    void native.onStartCall(() => {
      if (disposed) return;
      ignoreInitialChord.current = true;
      cancel();
      inCall.current = true;
      setCallMode(true);
    }).then(register);
    void native.onVoice((signal) => {
      if (disposed) return;
      ignoreInitialChord.current = true;
      if (signal === "start") beginChord();
      else if (hotkeyVoice.current) stop();
    }).then(async (unlisten) => {
      register(unlisten);
      // A press can precede page load, but a newer stop/dismiss beats this snapshot.
      if (disposed || ignoreInitialChord.current) return;
      const listening = await native.voiceListening();
      if (!disposed && !ignoreInitialChord.current && listening) beginChord();
    });
    return () => {
      disposed = true;
      subscriptions.forEach((unlisten) => unlisten());
    };
  }, [start, stop, cancel, isActive, stopVoice]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented || event.isComposing || event.repeat) return;
      if (capturing && !native.isNative) return; // The screen selector handles Escape.
      event.preventDefault();
      if (inCall.current || isActive()) stopVoice();
      else dismiss();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [capturing, dismiss, isActive, stopVoice]);

  useEffect(() => {
    bodyRef.current?.scrollTo({ top: bodyRef.current.scrollHeight, behavior: "smooth" });
  }, [messages.length, dotStatus]);

  function suggest(text: string) {
    setDraft((old) => old.trim() ? `${old}\n${text}` : text);
    inputRef.current?.focus();
  }

  function snip() {
    setUseScreen(true);
    if (native.isNative) void captureScreen();
    else setCapturing(true);
  }

  async function submit() {
    const text = draft.trim();
    if (!text) return;
    setDraft("");
    await send(text, { shadow: shadowMode, useSelection: useScreen && Boolean(selection) });
  }

  if (callMode) {
    return (
      <div className="panel panel--call">
        <CallView
          onEnd={endCall}
          onReviewTask={(text) => {
            endCall();
            setDraft((current) => current.trim() ? `${current}\n${text}` : text);
          }}
        />
      </div>
    );
  }

  return (
    <div className="panel">
      <header className="panel__header" data-tauri-drag-region>
        <img src="/branding/dobot-icon.png" alt="" width={24} height={24} draggable={false} />
        <span className="panel__title" data-tauri-drag-region>Quick chat</span>
        <span
          className={`chip ${connected ? "chip--ok" : "chip--danger"} chip--detail`}
          title={connected ? (dotDetail ? `${statusLabel(dotStatus)} — ${dotDetail}` : connectionDetail) : connectionDetail}
        >
          {connected
            ? dotDetail && (dotStatus === "EXECUTING" || dotStatus === "THINKING")
              ? dotDetail
              : statusLabel(dotStatus)
            : "reconnecting"}
        </span>
        <span className="panel__spacer" data-tauri-drag-region />
        <button className="ghost" aria-label="Hide quick chat" title="Hide quick chat (Esc)" onClick={dismiss}>
          —
        </button>
      </header>

      <div className="panel__body" ref={bodyRef}>
        {approvals.length > 0 && (
          <>
            <div className="row">
              <strong>Approval required</strong>
              <span className={`risk risk--${approvals[0].risk}`}>{approvals[0].risk}</span>
            </div>
            {approvals.map((approval) => (
              <ApprovalCard key={approval.id} approval={approval} />
            ))}
          </>
        )}

        {!messages.length && !approvals.length && !lastError && (
          <section className="quick-start">
            <h2>{selection ? "Ask about this selection" : "What are you working on?"}</h2>
            <p>{selection ? "Review the image below before sending." : "Pick a starting point, then edit your request."}</p>
            {[
              { Icon: IconCrop, title: selection ? "Explain this selection" : "Explain part of my screen",
                text: "Explain this selection in plain language.", screen: true },
              { Icon: IconFile, title: "Find next steps", text: selection ? "List the actions and deadlines in this selection." : "Find the next steps, owners and deadlines in these notes: " },
              { Icon: IconChat, title: "Draft a reply", text: selection ? "Draft a concise reply to this selection. Do not send it." : "Draft a concise reply. Do not send it. Here's the context: " },
            ].map(({ Icon, title, text, screen }) => (
              <button type="button" key={title} disabled={capturing || voice.phase !== "idle"} onClick={() => {
                suggest(text);
                if (screen && !selection) snip();
              }}>
                <Icon size={18} /> {title}<span aria-hidden="true">↗</span>
              </button>
            ))}
          </section>
        )}

        {messages.map((message) => (
          <div key={message.id} className={`message ${message.role === "user" ? "message--user" : ""}`}>
            <div className="message__meta">
              <span className="message__role">{message.role === "user" ? "You" : "Dobot"}</span>
              {message.status && <span className={`status status--${message.status}`}>{message.status}</span>}
              <span>{new Date(message.createdAt).toLocaleTimeString()}</span>
            </div>
            <div>{message.text}</div>
            {message.research && (
              <div className={`research-meta ${message.research.degraded ? "research-meta--degraded" : ""}`}>
                <strong>
                  {message.research.engine === "deepagents"
                    ? "DeepAgents report"
                    : message.research.engine === "tavily_fallback"
                      ? "Quick research fallback"
                      : "Quick research"}
                </strong>
                {message.research.notice && <span>{message.research.notice}</span>}
              </div>
            )}
            {message.plan && message.plan.steps.length > 0 && <PlanView plan={message.plan} />}
            {message.sources && message.sources.length > 0 && (
              <div className="sources">
                <strong>Sources</strong>
                {message.sources.slice(0, 6).map((source, index) => (
                  <span key={index}>
                    [{index + 1}] {source.title || source.url}
                  </span>
                ))}
              </div>
            )}
          </div>
        ))}

        {lastError && <div className="notice notice--danger">{lastError}</div>}
      </div>

      <footer className="panel__footer">
        <div className="chip-row">
          <button
            className={`chip ${shadowMode ? "chip--warn" : ""}`}
            onClick={() => void setShadowMode(!shadowMode)}
            title="Plan actions without executing them"
          >
            {shadowMode ? "Shadow mode: on" : "Shadow mode: off"}
          </button>
          <button
            className={`chip ${selection ? "chip--ok" : ""}`}
            onClick={snip}
            disabled={capturing}
          >
            {selection ? "Screen selected" : "Select screen"}
          </button>
          {native.isNative && (
            <button
              className="chip"
              onClick={() => void captureActiveWindow()}
              disabled={capturing}
              title="Show Dobot the window you are in (Ctrl+Alt+L) — you check it before it goes"
            >
              This window
            </button>
          )}
          {selection && (
            <button className="chip" onClick={clearSelection}>
              clear
            </button>
          )}
          {working && <button className="chip chip--danger" onClick={() => void kill()} title="Stop all running tasks">
            Stop all
          </button>}
        </div>

        {selection?.image && (
          <img className="mini-thumb" src={previewDataUrl(selection) ?? undefined} alt="selected region" />
        )}

        <div className={`composer ${voice.phase !== "idle" ? "composer--listening" : ""}`}>
          {voice.phase !== "idle" ? (
            <>
              <button
                className="chip"
                onClick={() => voice.cancel()}
                title="Discard what was said (Esc)"
                aria-label="Discard recording"
              >
                ✕
              </button>
              {voice.phase === "recording" ? (
                <span className="wave" aria-hidden="true">
                  {voice.levels.map((level, index) => (
                    <span key={index} className="wave__bar" style={{ height: `${Math.max(8, level * 100)}%` }} />
                  ))}
                </span>
              ) : (
                <span className="listening__label" role="status">
                  Writing it down…
                </span>
              )}
            </>
          ) : (
            <>
              <textarea
                aria-label="Message Dobot"
                value={draft}
                ref={inputRef}
                autoFocus
                placeholder={selection ? "Ask about the selected region…" : "Ask Dobot — or tap the mic and speak…"}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                    event.preventDefault();
                    void submit();
                  }
                }}
                rows={1}
              />
              {voice.error && (
                <span className="chat__voice-error" title={voice.error} role="alert">
                  mic
                </span>
              )}
              <button
                className="chip chat__mic"
                onClick={() => void voice.start()}
                aria-label="Dictate a draft"
                title="Dictate a draft to review before sending"
              >
                <IconMic />
              </button>
            </>
          )}
          <button
            className="primary"
            onClick={() => (voice.phase === "recording" ? voice.stop() : void submit())}
            disabled={voice.phase === "processing" || (voice.phase === "idle" && !draft.trim())}
            title={
              voice.phase === "recording"
                ? hotkeyVoice.current
                  ? "Send what you said"
                  : "Write it into the box"
                : "Send (Enter)"
            }
          >
            {voice.phase === "recording" && !hotkeyVoice.current ? "Transcribe" : "Send"}
          </button>
        </div>
        {voice.phase === "recording" && (
          <div className="listening__hint">
            {hotkeyVoice.current
              ? "Let go of Ctrl+Shift+Space (or press it again) to send · Esc to cancel"
              : "Say it all, then Transcribe — it lands in the box to check · Esc to cancel"}
          </div>
        )}
        <div className="row" style={{ justifyContent: "space-between" }}>
          {selection && <label className="row" style={{ gap: 6, color: "var(--text-dim)", fontSize: 12 }}>
            <input
              type="checkbox"
              checked={useScreen}
              style={{ width: "auto" }}
              onChange={(event) => setUseScreen(event.target.checked)}
            />
            include selected screen
          </label>}
          <span className="mono" style={{ color: "var(--text-dim)" }}>
            Enter to send · Shift+Enter for a new line
          </span>
        </div>
      </footer>
    </div>
  );
}
