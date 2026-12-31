import { useEffect, useRef, useState, type PointerEvent } from "react";
import { useMicrophoneActive } from "../services/microphoneSignal";
import { native } from "../services/native";
import { useDobot } from "../store/dobotStore";
import { dotLabel, Orb, type DotState } from "./DotSurface";
import type { DotStatus } from "../types";

const LABELS: Record<DotStatus, string> = {
  IDLE: "Dobot is ready", LISTENING: "Dobot is listening", THINKING: "Dobot is thinking",
  EXECUTING: "Dobot is working on your computer", APPROVAL_REQUIRED: "Dobot needs your approval",
  COMPLETED: "Done", ERROR: "Dobot hit an error", KILLED: "Stopped",
};
export function statusLabel(status: DotStatus): string { return LABELS[status]; }

export function useDotState(): DotState {
  const mic = useMicrophoneActive();
  const connected = useDobot((s) => s.connected);
  const pending = useDobot((s) => s.approvals.length);
  const status = useDobot((s) => s.dotStatus);
  const detail = useDobot((s) => s.dotDetail);
  const [expired, setExpired] = useState(false);
  useEffect(() => {
    setExpired(false);
    if (["COMPLETED", "ERROR", "KILLED"].includes(status)) {
      const timer = window.setTimeout(() => setExpired(true), 3200);
      return () => window.clearTimeout(timer);
    }
  }, [status, detail]);
  const current = expired || status === "APPROVAL_REQUIRED" && !pending ? "IDLE" : status;
  return { status: mic ? "LISTENING" : !connected ? "OFFLINE" : current === "IDLE" && pending ? "APPROVAL_REQUIRED" : current, pending, detail };
}

interface Props {
  onMenu?: () => void;
  onPanel?: () => void;
  onReview?: () => void;
  onDrag?: (dx: number, dy: number) => void;
}

const DOUBLE_MS = 320;
export function DobotDot({ onMenu = () => void native.toggleMenu(), onPanel = () => void native.togglePanel(),
  onReview, onDrag }: Props = {}) {
  const state = useDotState();
  const press = useRef<{ id: number; x: number; y: number; dragging: boolean; second: boolean } | null>(null);
  const pending = useRef<number | null>(null);
  function clearClick() {
    if (pending.current !== null) window.clearTimeout(pending.current);
    pending.current = null;
  }
  useEffect(() => {
    const reset = () => { press.current = null; clearClick(); };
    window.addEventListener("blur", reset);
    document.addEventListener("visibilitychange", reset);
    return () => {
      reset();
      window.removeEventListener("blur", reset);
      document.removeEventListener("visibilitychange", reset);
    };
  }, []);

  function down(e: PointerEvent<HTMLButtonElement>) {
    if (e.button !== 0 || !e.isPrimary) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    const second = pending.current !== null;
    clearClick();
    press.current = { id: e.pointerId, x: e.screenX, y: e.screenY, dragging: false, second };
  }
  function move(e: PointerEvent<HTMLButtonElement>) {
    const p = press.current;
    if (!p || p.id !== e.pointerId) return;
    const dx = e.screenX - p.x, dy = e.screenY - p.y;
    if (!p.dragging && Math.hypot(dx, dy) < 5) return;
    clearClick();
    p.dragging = true;
    if (native.isNative) {
      // Enter the OS drag loop only after real movement. Windows can consume
      // pointerup there, so retire the gesture before crossing into Tauri.
      press.current = null;
      e.currentTarget.releasePointerCapture(e.pointerId);
      void native.closeMenu();
      void native.startDragging();
    } else {
      onDrag?.(dx, dy);
      p.x = e.screenX; p.y = e.screenY;
    }
  }
  function up(e: PointerEvent<HTMLButtonElement>) {
    const p = press.current;
    if (!p || p.id !== e.pointerId) return;
    press.current = null;
    if (p.dragging || e.button !== 0) return;
    if (p.second) { onPanel(); return; }
    pending.current = window.setTimeout(() => { pending.current = null; onMenu(); }, DOUBLE_MS);
  }
  const hint = `${dotLabel(state)}\nClick: actions · Double-click: quick chat · Drag: move\nRight-click: ${state.pending ? "review approvals" : "tasks"}`;
  return <div className="companion-shell">
    <button type="button" className="companion-button" title={hint} aria-label={hint} aria-haspopup="dialog"
      onPointerDown={down} onPointerMove={move} onPointerUp={up}
      onLostPointerCapture={() => { press.current = null; }}
      onPointerCancel={() => { press.current = null; clearClick(); }}
      onClick={(e) => { if (e.detail === 0) { clearClick(); onMenu(); } }}
      onKeyDown={(e) => { if (e.key === "Escape") clearClick(); }}
      onContextMenu={(e) => {
        e.preventDefault(); clearClick();
        if (onReview) onReview(); else void native.openDashboard(state.pending ? "approvals" : "tasks");
      }}>
      <Orb state={state} />
    </button>
  </div>;
}
