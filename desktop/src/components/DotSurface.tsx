import { useRef, type CSSProperties, type KeyboardEvent } from "react";
import { IconChat, IconCrop, IconPhone } from "./Icons";
import type { DotStatus } from "../types";
import "./dot.css";

const labels = {
  IDLE: "Ready", LISTENING: "Listening", THINKING: "Thinking", EXECUTING: "Working",
  APPROVAL_REQUIRED: "Review", COMPLETED: "Done", ERROR: "Error", KILLED: "Stopped",
  OFFLINE: "Offline",
};
export type DotState = { status: DotStatus | "OFFLINE"; pending: number; detail?: string };

export function dotLabel({ status, pending, detail }: DotState) {
  const action = (status === "THINKING" || status === "EXECUTING") && detail && detail !== "current status";
  return `Dobot · ${labels[status]}${action ? `: ${detail}` : ""}${pending ? ` · ${pending} pending approval${pending === 1 ? "" : "s"}` : ""}`;
}

function Count({ value }: { value: number }) {
  return value > 0 ? <span aria-hidden="true" className="companion-count">{value > 99 ? "99+" : value}</span> : null;
}

/** Shared by the native dot, menu hub and browser dock. No background screenshots. */
export function Orb({ state, badge = true }: { state: DotState; badge?: boolean }) {
  return <span className="companion-orb" data-state={state.status} aria-hidden="true">
    <span className="companion-orbit" />
    <img src="/branding/dobot-icon.png" alt="" draggable={false} />
    {state.status === "LISTENING" && <span className="companion-wave"><i /><i /><i /><i /><i /></span>}
    {badge && <Count value={state.pending} />}
    {state.status === "OFFLINE" && <span className="companion-offline" />}
    {badge && (state.status === "ERROR" || state.status === "COMPLETED" || state.status === "KILLED") &&
      <span className="companion-result">{state.status === "COMPLETED" ? "✓" : state.status === "ERROR" ? "!" : "■"}</span>}
  </span>;
}

const actions = [
  { id: "chat", label: "Chat", key: "c", hint: "Open quick chat", Icon: IconChat },
  { id: "snip", label: "Snip", key: "s", hint: "Select a screen region", Icon: IconCrop },
  { id: "voice", label: "Voice", key: "v", hint: "Start a voice call", Icon: IconPhone },
  { id: "tasks", label: "Tasks", key: "t", hint: "View tasks and results", path: "M9 5h12M9 12h12M9 19h12M2 5l1 1 2-2M2 12l1 1 2-2M2 19l1 1 2-2" },
  { id: "approvals", label: "Review", key: "a", hint: "Review pending approvals", path: "M12 2 3 6v5q0 7 9 11 9-4 9-11V6zM8 12l3 3 5-6" },
  { id: "settings", label: "Settings", key: "g", hint: "Open settings and privacy", path: "M2 7h4m6 0h10M2 17h10m6 0h4M12 7a3 3 0 1 1-6 0 3 3 0 0 1 6 0M18 17a3 3 0 1 1-6 0 3 3 0 0 1 6 0" },
] as const;
export type DotAction = (typeof actions)[number]["id"];

interface WheelProps {
  state: DotState;
  onPick: (action: DotAction) => void;
  onClose: () => void;
}

export function ActionWheel({ state, onPick, onClose }: WheelProps) {
  const root = useRef<HTMLDivElement>(null);
  function move(e: KeyboardEvent) {
    if (e.altKey || e.metaKey || e.ctrlKey || e.repeat) return;
    const key = e.key.toLowerCase();
    const match = actions.find((a) => a.key === key);
    const buttons = root.current?.querySelectorAll<HTMLButtonElement>(".companion-action");
    if (match) onPick(match.id);
    else if (key === "escape") onClose();
    else if (buttons && ["arrowup", "arrowdown", "arrowleft", "arrowright", "home", "end"].includes(key)) {
      const index = Array.from(buttons).indexOf(document.activeElement as HTMLButtonElement);
      const shift = key === "arrowleft" || key === "arrowup" ? -1 : 1;
      const next = key === "home" ? 0 : key === "end" ? buttons.length - 1 :
        index === -1 ? 0 : (index + shift + buttons.length) % buttons.length;
      buttons[next].focus();
    } else return;
    e.preventDefault();
    e.stopPropagation();
  }
  return <div className="companion-wheel" ref={root} tabIndex={-1} role="group" aria-label="Dobot quick actions" onKeyDown={move}>
    {actions.map((a, index) => (
      <button key={a.id} type="button" className="companion-action" data-action={a.id}
        style={{ "--angle": `${60 * index}deg` } as CSSProperties}
        onClick={() => onPick(a.id)} title={`${a.hint} (${a.key.toUpperCase()})`}
        aria-label={a.id === "approvals" ? `Review approvals (${state.pending})` : a.hint} aria-keyshortcuts={a.key}>
        <span className="companion-sector" />
        <span className="companion-caption">
          {"Icon" in a ? <a.Icon size={23} /> : <svg viewBox="0 0 24 24" width={23} height={23} fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={a.path} /></svg>}
          {a.label}
          {a.id === "approvals" && <Count value={state.pending} />}
        </span>
      </button>
    ))}
    <button className="companion-center" type="button" aria-label="Close quick actions" title={`${dotLabel(state)} · Close (Esc)`} onClick={onClose}>
      <Orb state={state} badge={false} />
      <span role="status">{labels[state.status]}</span>
    </button>
  </div>;
}
