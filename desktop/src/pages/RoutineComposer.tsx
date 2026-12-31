import { useEffect, useRef, useState } from "react";
import { api, request } from "../services/api";
import type { AutomationRecord, TaskRecord } from "../types";
import "./RoutineComposer.css";

type Preview = {
  review_id: string;
  next_runs: string[];
  timezone: string;
  instructions: string;
};

const days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const DATE = "{{date}}";
const FOLDER = "{{folder}}";

function message(error: unknown) {
  return error instanceof Error ? error.message : String(error);
}

export function RoutineComposer({ onSaved }: { onSaved: () => Promise<void> }) {
  const [tasks, setTasks] = useState<TaskRecord[] | null>(null);
  const [source, setSource] = useState("");
  const [name, setName] = useState("");
  const [prompt, setPrompt] = useState("");
  const [folder, setFolder] = useState("");
  const [day, setDay] = useState("fri");
  const [time, setTime] = useState("09:00");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");
  const editor = useRef<HTMLTextAreaElement>(null);

  async function refresh() {
    setError("");
    try {
      setTasks(await api.tasks("COMPLETED"));
    } catch (err) {
      setError(message(err));
    }
  }

  useEffect(() => { void refresh(); }, []);

  function select(id: string) {
    const task = tasks?.find((item) => item.id === id);
    setSource(id);
    setName(task?.title.slice(0, 120) ?? "");
    setPrompt(task?.description || task?.title || "");
    setFolder("");
    setPreview(null);
    setError("");
    setSuccess("");
  }

  function insert(token: string) {
    const field = editor.current;
    if (!field) return;
    const start = field.selectionStart;
    const before = prompt.slice(0, start);
    const after = prompt.slice(field.selectionEnd);
    const text = (/\S$/.test(before) ? " " : "") + token + (/^\w/.test(after) ? " " : "");
    setPrompt(before + text + after);
    requestAnimationFrame(() => {
      field.focus();
      field.setSelectionRange(start + text.length, start + text.length);
    });
  }

  const [hour, minute] = time.split(":");
  const cadence = day === "*" ? "Every day" : day === "mon-fri" ? "Weekdays" :
    `Every ${days.find((label) => label.toLowerCase().startsWith(day))}`;
  const draft = {
    source_id: source, name, prompt, folder: prompt.includes(FOLDER) ? folder : "",
    schedule: `${Number(minute)} ${Number(hour)} * * ${day}`,
  };

  async function submit() {
    setBusy(true);
    setError("");
    try {
      if (!preview) {
        setPreview(await request<Preview>("/automations/routines/preview", {
          method: "POST", body: JSON.stringify(draft),
        }));
        return;
      }
      const saved = await request<AutomationRecord>("/automations/routines", {
        method: "POST", body: JSON.stringify({ ...draft, review_id: preview.review_id }),
      });
      select("");
      setSuccess(`${saved.name} scheduled. Next run: ${new Date(preview.next_runs[0]).toLocaleString()}.`);
      await onSaved();
    } catch (err) {
      setPreview(null);
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="routine" aria-label="Repeat a completed task">
      <div className="routine__heading">
        <div>
          <strong>{preview ? "Review your routine" : "Repeat a completed task"}</strong>
          <div>Reuse the instructions, not the original actions or approvals.</div>
        </div>
        {!source && <button className="ghost" onClick={() => void refresh()}>Refresh tasks</button>}
      </div>
      {!preview ? (
        <fieldset disabled={busy}>
          {tasks?.length === 0 ? (
            <div className="subtle">Complete a task in Chat to reuse it here, or start from scratch below.</div>
          ) : (
            <select aria-label="Completed task" value={source} onChange={(e) => select(e.target.value)} disabled={!tasks}>
              <option value="">{tasks ? "Choose a recent task…" : "Loading completed tasks…"}</option>
              {tasks?.map((task) => (
                <option value={task.id} key={task.id}>
                  {new Date(task.updated_at || task.created_at).toLocaleDateString()} · {task.title || task.description.slice(0, 90)}
                </option>
              ))}
            </select>
          )}
          {source && (
            <>
              <div className="routine__grid">
                <label>Name<input maxLength={120} value={name} onChange={(e) => setName(e.target.value)} /></label>
                <label>Repeat
                  <select value={day} onChange={(e) => setDay(e.target.value)}>
                    <option value="*">Every day</option>
                    <option value="mon-fri">Weekdays</option>
                    {days.map((label) => <option key={label} value={label.slice(0, 3).toLowerCase()}>Every {label}</option>)}
                  </select>
                </label>
                <label>Time<input type="time" value={time} onChange={(e) => setTime(e.target.value)} /></label>
              </div>
              <label>Instructions for each run
                <textarea rows={4} ref={editor} value={prompt} maxLength={8000} onChange={(e) => setPrompt(e.target.value)} />
              </label>
              <div className="routine__tokens">
                Insert at cursor
                <button className="chip" onClick={() => insert(DATE)}>+ Run date</button>
                <button className="chip" onClick={() => insert(FOLDER)}>+ Folder</button>
              </div>
              {prompt.includes(FOLDER) && (
                <label>Folder path · the routine pauses if this folder moves or is replaced
                  <input placeholder="Absolute path in your workspace" value={folder} onChange={(e) => setFolder(e.target.value)} />
                </label>
              )}
              <div className="routine__footer">
                <span>Previewing won’t run the task.</span>
                <button className="primary" disabled={!time || !prompt.trim() || !name.trim() || (prompt.includes(FOLDER) && !folder.trim())} onClick={() => void submit()}>
                  {busy ? "Checking…" : "Preview routine →"}
                </button>
              </div>
            </>
          )}
        </fieldset>
      ) : (
        <div aria-live="polite">
          <div className="routine__review">
            <div>
              <small>First run · {name}</small>
              <div className="routine__instructions">{preview.instructions}</div>
            </div>
            <div>
              <small>{cadence} · {preview.timezone}</small>
              <ol>
                {preview.next_runs.map((date) => (
                  <li key={date}>{new Date(date).toLocaleString(undefined, {
                    weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
                    timeZone: preview.timezone === "local" ? undefined : preview.timezone,
                  })}</li>
                ))}
              </ol>
            </div>
          </div>
          <div className="routine__footer">
            <span>Each run follows your current approval rules.</span>
            <button disabled={busy} onClick={() => setPreview(null)}>Edit</button>
            <button className="primary" disabled={busy} onClick={() => void submit()}>{busy ? "Saving…" : "Confirm schedule"}</button>
          </div>
        </div>
      )}
      {error && <div role="alert" className="notice notice--danger">{error}</div>}
      {success && <div role="status" className="notice">{success}</div>}
    </section>
  );
}
