import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { native } from "../services/native";
import { useDobot } from "../store/dobotStore";
import { ActionWheel, type DotAction } from "./DotSurface";
import { useDotState } from "./DobotDot";

function closeNative() { void native.closeMenu(); }
async function chooseNative(id: DotAction) {
  await native.closeMenu();
  if (id === "chat") return native.openPanel();
  if (id === "snip") return native.openOverlay();
  if (id === "voice") return native.startVoiceCall();
  return native.openDashboard(id);
}

export function DotMenu({ onPick = chooseNative, onClose = closeNative }: {
  onPick?: (id: DotAction) => void;
  onClose?: () => void;
} = {}) {
  const state = useDotState();
  const [opening, setOpening] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  const chosen = useRef(false);
  useLayoutEffect(() => {
    if (opening > 0) root.current?.querySelector<HTMLElement>(".companion-wheel")?.focus({ preventScroll: true });
  }, [opening]);
  useEffect(() => {
    let active = true;
    let timer = 0;
    let unlisten: (() => void) | undefined;
    const host = root.current!;
    function dismiss() {
      window.clearTimeout(timer);
      if (!chosen.current) closeRef.current();
      chosen.current = true;
    }
    function arm() {
      window.clearTimeout(timer);
      timer = window.setTimeout(dismiss, 15000);
    }
    function show() {
      if (!active) return;
      chosen.current = false;
      setOpening((n) => n + 1);
      arm();
      void useDobot.getState().refreshApprovals();
    }
    function key(e: KeyboardEvent) {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); dismiss(); }
      else arm();
    }
    // The Tauri webview is created once and hidden between picks. Each show
    // gets its own idle budget; mouse or keyboard use extends it.
    if (!native.isNative || document.hasFocus()) show();
    void native.onMenuOpened(show).then((off) => { if (!active) off?.(); else unlisten = off ?? undefined; });
    window.addEventListener("blur", dismiss);
    // Arrow keys are consumed by the wheel. Count them before its handler stops propagation.
    window.addEventListener("keydown", key, true);
    host.addEventListener("pointermove", arm);
    host.addEventListener("pointerdown", arm);
    return () => {
      active = false; unlisten?.();
      window.clearTimeout(timer);
      window.removeEventListener("blur", dismiss);
      window.removeEventListener("keydown", key, true);
      host.removeEventListener("pointermove", arm);
      host.removeEventListener("pointerdown", arm);
    };
  }, []);
  return <div className="companion-host" ref={root} tabIndex={-1} role="dialog" aria-label="Quick actions"
    onPointerDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
    <ActionWheel key={opening} state={state} onClose={onClose} onPick={(id) => {
      if (chosen.current) return;
      chosen.current = true;
      void onPick(id);
    }} />
  </div>;
}
