import { useEffect, useState } from "react";
import { useDobot } from "../store/dobotStore";
import { IconSearch } from "./Icons";
import "./workspace.css";

const groups = [
  ["Your work", ["tasks", "approvals", "automations", "activity"]],
  ["Personalize", ["memory", "identity", "skills", "guide"]],
  ["System", ["overview", "security", "doctor", "settings"]],
] as const;

const glyphs: Record<string, string> = {
  tasks: "M9 5h12M9 12h12M9 19h12M2 5l1 1 2-2M2 12l1 1 2-2M2 19l1 1 2-2",
  approvals: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M8 12l3 3 5-6",
  automations: "M20 8a9 9 0 1 0 0 8M20 3v5h-5M12 7v5l3 2",
  activity: "M2 12h5l3-8 4 16 3-8h5",
  memory: "M3 7l9-5 9 5-9 5zM3 12l9 5 9-5M3 17l9 5 9-5",
  identity: "M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0M4 21a8 7 0 0 1 16 0",
  skills: "M13 2 4 14h7l-1 8 10-13h-8z",
  guide: "M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14",
  overview: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  security: "M12 2 3 6v5q0 7 9 11 9-4 9-11V6zM8 12l3 3 5-6",
  doctor: "M3 4h18v14H3zM8 22h8M12 18v4M9 11h6m-3-3v6",
  settings: "M2 7h4m6 0h10M2 17h10m6 0h4M12 7a3 3 0 1 1-6 0 3 3 0 0 1 6 0M18 17a3 3 0 1 1-6 0 3 3 0 0 1 6 0",
};

type Props = {
  sections: readonly { id: string; label: string; hint: string }[];
  onClose: () => void;
  onPick: (id: string) => void;
};

export function WorkspaceGrid({ sections, onClose, onPick }: Props) {
  const [query, setQuery] = useState("");
  const connected = useDobot((s) => s.connected);
  const approvals = useDobot((s) => s.approvals.length);
  const dashboard = useDobot((s) => s.dashboard);
  const refresh = useDobot((s) => s.refreshDashboard);
  useEffect(() => { if (connected) void refresh(); }, [connected, refresh]);
  const filter = query.trim().toLowerCase();
  const matches = sections.filter((item) => `${item.label} ${item.hint}`.toLowerCase().includes(filter));
  const review = dashboard?.tasks.by_status.RECOVERY_REQUIRED ?? 0;
  return (
    <div className="chat__workspace" onKeyDown={(e) => {
      if (e.key === "Escape") query ? setQuery("") : onClose();
    }}>
      <div className="chat__section-bar">
        <button className="ghost" onClick={onClose}>← Chat</button>
        <span className="chat__composer-spacer" />
        <span className="subtle">{connected ? "Connected" : "Disconnected · status may be stale"}</span>
      </div>
      <div className="workhub-scroll">
        <div className="workhub">
          <header>
            <h1>Workspace</h1>
            <label className="workhub-search">
              <IconSearch size={17} />
              <input aria-label="Find a workspace section" type="search" placeholder="Find a section" value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter" && matches.length === 1) onPick(matches[0].id); }} />
            </label>
          </header>
          {connected && !filter && (approvals > 0 || review > 0) && (
            <div className="workhub-alerts">
              {approvals > 0 && <button onClick={() => onPick("approvals")}>Waiting for approval: {approvals} →</button>}
              {review > 0 && <button onClick={() => onPick("tasks")}>Interrupted tasks to review: {review} →</button>}
            </div>
          )}
          {!matches.length && <p role="status">No matching sections. <button onClick={() => setQuery("")}>Clear search</button></p>}
          {groups.map(([title, ids]) => {
            const items = ids.flatMap((id) => matches.filter((item) => item.id === id));
            if (!items.length) return null;
            return <section key={title} aria-label={title}>
              <h2>{title}</h2>
              <div className="workhub-links">
                {items.map((item) => <button key={item.id} onClick={() => onPick(item.id)}>
                  <svg viewBox="0 0 24 24" width="21" height="21" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round"><path d={glyphs[item.id]} /></svg>
                  <span><strong>{item.label}</strong><small>{item.hint}</small></span>
                </button>)}
              </div>
            </section>;
          })}
        </div>
      </div>
    </div>
  );
}
