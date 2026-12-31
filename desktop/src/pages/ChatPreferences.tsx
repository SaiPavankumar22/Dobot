import { useEffect, useRef, useState } from "react";
import { request } from "../services/api";
import { useDobot } from "../store/dobotStore";
import "./ChatPreferences.css";

interface Preference {
  id: string;
  project_id: string;
  key: string;
  value: string;
  expires_at: string | null;
  updated_at: string;
  last_used_at: string | null;
}

const endpoint = "/memory/preferences";
const dateLabel = (iso: string) => new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
function localDate(iso: string) {
  const date = new Date(iso);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

export function ChatPreferences() {
  const active = useDobot((s) => s.activeConversationId);
  const chats = useDobot((s) => s.conversations);
  const [selection, setSelection] = useState(active || "");
  const [items, setItems] = useState<Preference[]>([]);
  const [editing, setEditing] = useState<Preference | null>(null);
  const [removing, setRemoving] = useState("");
  const [name, setName] = useState("");
  const [value, setValue] = useState("");
  const [expiry, setExpiry] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [reload, setReload] = useState(0);
  const valueInput = useRef<HTMLInputElement>(null);
  const project = selection || active || "";
  const titles = new Map(chats.map((chat) => [chat.id, chat.title || "Untitled chat"]));
  if (active && !titles.has(active)) titles.set(active, "New chat");
  for (const item of items) {
    if (!titles.has(item.project_id)) titles.set(item.project_id, `Earlier chat · ${item.project_id.slice(-8)}`);
  }
  const rows = items.filter((item) => item.project_id === project &&
    (!item.expires_at || Date.parse(item.expires_at) > Date.now()));

  // Reconcile usage stamps and expirations when returning from another window.
  useEffect(() => {
    function refresh() {
      if (!busy && !editing && !name && !value) setReload((n) => n + 1);
    }
    window.addEventListener("focus", refresh);
    return () => window.removeEventListener("focus", refresh);
  }, [busy, editing, name, value]);

  useEffect(() => {
    let ignore = false;
    setLoading(true);
    setError("");
    request<Preference[]>(endpoint)
      .then((data) => { if (!ignore) setItems(data); })
      .catch((err) => { if (!ignore) setError(err.message); })
      .finally(() => { if (!ignore) setLoading(false); });
    return () => { ignore = true; };
  }, [reload]);

  function edit(item: Preference | null) {
    setEditing(item);
    setName(item?.key ?? "");
    setValue(item?.value ?? "");
    setExpiry(item?.expires_at ? localDate(item.expires_at) : "");
    setRemoving("");
    setMessage("");
    setError("");
    if (item) valueInput.current?.focus();
  }

  async function save() {
    if (!project || loading || busy || !name.trim() || !value.trim()) return;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const saved = await request<Preference>(editing ? `${endpoint}/${editing.id}` : endpoint, {
        method: editing ? "PUT" : "POST",
        body: JSON.stringify({ project_id: project, key: name.trim(), value: value.trim(), confirmed: true,
          expires_at: expiry ? new Date(`${expiry}T23:59:59`).toISOString() : null }),
      });
      setItems((old) => [saved, ...old.filter((row) => row.id !== saved.id)]);
      edit(null);
      setMessage(editing ? "Correction saved for future turns." : "Saved for this chat only.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save this preference.");
    } finally {
      setBusy(false);
    }
  }

  async function forget(item: Preference) {
    setBusy(true);
    setMessage("");
    setError("");
    try {
      await request(`${endpoint}/${item.id}?project_id=${encodeURIComponent(item.project_id)}`, { method: "DELETE" });
      setItems((old) => old.filter((row) => row.id !== item.id));
      setRemoving("");
      if (!titles.has(item.project_id) || (!chats.some((chat) => chat.id === item.project_id) && rows.length === 1)) {
        setSelection(active || "");
      }
      setMessage("Preference removed. Past messages are unchanged.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not remove this preference.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="chat-prefs" aria-label="Chat preferences">
      <div className="chat-prefs__head">
        <div>
          <h3>Chat preferences</h3>
          <p>Choose what Dobot includes on every turn in one chat.</p>
        </div>
        <label>Only in this chat
          <select disabled={busy || !!editing} value={project} onChange={(e) => {
            setSelection(e.target.value);
            edit(null);
          }}>
            {!project && <option value="">Choose a chat</option>}
            {[...titles].map(([id, title]) => <option key={id} value={id}>{id === active ? "Current · " : ""}{title}</option>)}
          </select>
        </label>
      </div>
      <form onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <fieldset disabled={!project || busy || loading}>
          <label>Preference<input required maxLength={60} value={name} placeholder="e.g. Currency" onChange={(e) => setName(e.target.value)} /></label>
          <label>Value<input required maxLength={240} ref={valueInput} value={value} placeholder="e.g. EUR" onChange={(e) => setValue(e.target.value)} /></label>
          <label>Use through (optional)<input type="date" min={localDate(new Date().toISOString())} value={expiry} onChange={(e) => setExpiry(e.target.value)} /></label>
          <div className="chat-prefs__buttons">
            {editing && <button type="button" onClick={() => edit(null)}>Cancel</button>}
            <button type="submit" className="primary" disabled={!name.trim() || !value.trim()}>
              {editing ? "Confirm correction" : "Confirm & save"}
            </button>
          </div>
        </fieldset>
      </form>
      {error && <div role="alert">{error} <button disabled={busy} onClick={() => setReload((n) => n + 1)}>Refresh</button></div>}
      {message && <p role="status">{message}</p>}
      {loading ? <p>Loading preferences…</p> : !project ? <p>Open or select a chat to save preferences.</p> : (
        <div className="chat-prefs__rows">
          <div className="chat-prefs__label">Confirmed by you · {rows.length} of 6</div>
          {!rows.length && !error && <p>No preferences here yet. Leave the date empty to keep one until you forget it.</p>}
          {rows.map((row) => (
            <article key={row.id}>
              <div>
                <div className="chat-prefs__pair"><strong>{row.key}</strong><span>{row.value}</span></div>
                <p>Confirmed {dateLabel(row.updated_at)} · {row.expires_at ? `Expires ${dateLabel(row.expires_at)}` : "No expiry"}</p>
                <p>{row.last_used_at ? `Included ${dateLabel(row.last_used_at)} because this chat matched.` : "Not yet used in this chat."}</p>
              </div>
              <div className="chat-prefs__buttons">
                {removing === row.id ? <>
                  <button disabled={busy} onClick={() => setRemoving("")}>Cancel</button>
                  <button disabled={busy} className="danger" onClick={() => void forget(row)}>Confirm forget</button>
                </> : <>
                  <button disabled={busy || !!editing} onClick={() => edit(row)}>Correct</button>
                  <button disabled={busy || !!editing} className="ghost" onClick={() => setRemoving(row.id)}>Forget</button>
                </>}
              </div>
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
