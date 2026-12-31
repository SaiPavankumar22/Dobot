// Native windows are positioned by Tauri. The browser can only float inside this tab.
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useDobot } from "../store/dobotStore";
import { ChatPanel } from "./ChatPanel";
import { DobotDot } from "./DobotDot";
import { DotMenu } from "./DotMenu";
import type { DotAction } from "./DotSurface";

type View = "dot" | "menu" | "chat" | "voice";
type Position = { x: number; y: number };
const key = "dobot.browserDotPosition";
function fit({ x, y }: Position, size = 72) {
  return { x: Math.max(0, Math.min(x, innerWidth - size)), y: Math.max(0, Math.min(y, innerHeight - size)) };
}
function initialPosition(centered: boolean) {
  if (centered) return fit({ x: innerWidth / 2 - 36, y: innerHeight / 2 - 36 });
  try {
    const saved = JSON.parse(localStorage.getItem(key) ?? "null");
    if (Number.isFinite(saved?.x) && Number.isFinite(saved?.y)) return fit(saved);
  } catch { /* storage may be disabled */ }
  return fit({ x: innerWidth - 94, y: innerHeight - 110 });
}

export function BrowserCompanion({ initial, onSection }: {
  initial?: "menu" | "dot";
  onSection?: (id: string) => void;
}) {
  const [view, setView] = useState<View>(initial ?? "dot");
  const [pos, setPos] = useState(() => initialPosition(!!initial));
  const container = useRef<HTMLDivElement>(null);
  const capturing = useDobot((s) => s.capturing);
  const pending = useDobot((s) => s.approvals.length);
  useEffect(() => {
    function resize() { setPos((p) => fit(p)); }
    window.addEventListener("resize", resize);
    return () => window.removeEventListener("resize", resize);
  }, []);
  useEffect(() => {
    if (initial) return;
    const timer = window.setTimeout(() => {
      try { localStorage.setItem(key, JSON.stringify(pos)); } catch { /* session only */ }
    }, 160);
    return () => window.clearTimeout(timer);
  }, [pos, initial]);
  useEffect(() => {
    if (view !== "menu") return;
    const away = (event: Event) => {
      if (!container.current?.contains(event.target as Node)) setView("dot");
    };
    document.addEventListener("pointerdown", away);
    document.addEventListener("focusin", away);
    return () => {
      document.removeEventListener("pointerdown", away);
      document.removeEventListener("focusin", away);
    };
  }, [view]);
  function close() {
    setView("dot");
    requestAnimationFrame(() => container.current?.querySelector<HTMLButtonElement>(".companion-button")?.focus());
  }
  function pick(id: DotAction) {
    if (id === "chat" || id === "voice") { setView(id); return; }
    if (id === "snip") {
      setView("chat");
      useDobot.getState().setCapturing(true);
      return;
    }
    setView("dot");
    if (onSection) onSection(id);
    else window.location.hash = `#/${id}`;
  }
  const menu = fit({ x: pos.x - 119, y: pos.y - 119 }, 310);
  const panelLeft = pos.x >= 430 ? pos.x - 424 : Math.min(pos.x + 64, innerWidth - 438);
  return createPortal(<div ref={container} hidden={capturing}>
    <div className="companion-dock" style={{ left: pos.x, top: pos.y }}>
      {view !== "menu" && <DobotDot onMenu={() => setView("menu")} onPanel={() => setView(view === "dot" ? "chat" : "dot")}
        onReview={() => pick(pending ? "approvals" : "tasks")}
        onDrag={(dx, dy) => setPos((p) => fit({ x: p.x + dx, y: p.y + dy }))} />}
    </div>
    {view === "menu" && <div className="companion-popup" style={{ left: menu.x, top: menu.y }}>
      <DotMenu onClose={close} onPick={pick} />
    </div>}
    {(view === "chat" || view === "voice") && <div className="companion-panel" style={{ left: Math.max(8, panelLeft), top: Math.max(8, Math.min(innerHeight - 628, pos.y)) }}>
      <ChatPanel initialCall={view === "voice"} onDismiss={close} />
    </div>}
  </div>, document.body);
}
