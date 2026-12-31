import { useEffect, useMemo, useRef, useState } from "react";
import { Stats, Toolbar } from "../components/PageBits";
import { ApprovalCard } from "../components/ApprovalCard";
import { useDobot } from "../store/dobotStore";
import "./Tasks.css";
import { api, request } from "../services/api";
import { celebrate, useProgress } from "../services/gamification";
import type { TaskRecord, TaskStepRecord } from "../types";

type Filter = "all" | "active" | "waiting" | "done" | "failed" | "stopped";

const FILTERS = [
  { id: "all", label: "All" },
  { id: "active", label: "Active" },
  { id: "waiting", label: "Waiting" },
  { id: "done", label: "Completed" },
  { id: "failed", label: "Failed" },
  { id: "stopped", label: "Stopped" },
];

const ACTIVE = new Set(["PENDING", "QUEUED", "PLANNING", "IN_PROGRESS", "VERIFYING", "RETRYING"]);
const WAITING = new Set(["WAITING_APPROVAL", "WAITING_USER", "PAUSED", "RECOVERY_REQUIRED"]);

function bucket(status: TaskRecord["status"]): Filter {
  if (ACTIVE.has(status)) return "active";
  if (WAITING.has(status)) return "waiting";
  if (status === "COMPLETED") return "done";
  if (status === "CANCELLED") return "stopped";
  if (status === "FAILED") return "failed";
  return "all";
}

function when(value?: string | null): string {
  return value ? new Date(value).toLocaleString() : "—";
}

export function Tasks() {
  const [tasks, setTasks] = useState<TaskRecord[]>([]);
  const [title, setTitle] = useState("");
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState("");
  const revision = useRef(0);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<Filter>("all");

  // Poll watcher: the first load only records statuses (history earns nothing); every
  // later transition into COMPLETED is real progress — XP and a confetti burst.
  const seenStatuses = useRef<Map<string, string>>(new Map());
  const primed = useRef(false);

  async function load() {
    const current = ++revision.current;
    try {
      const next = await api.tasks();
      if (current !== revision.current) return;
      if (next.some((task) => task.status === "WAITING_APPROVAL")) void useDobot.getState().refreshApprovals();
      for (const task of next) {
        const before = seenStatuses.current.get(task.id);
        if (primed.current && before && before !== "COMPLETED" && task.status === "COMPLETED") {
          useProgress.getState().award("taskCompleted");
          celebrate();
        }
        seenStatuses.current.set(task.id, task.status);
      }
      primed.current = true;
      setTasks(next);
      setError(null);
    } catch (loadError) {
      if (current === revision.current) setError(String(loadError));
    }
  }

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), 4000);
    return () => window.clearInterval(timer);
  }, []);

  const stats = useMemo(() => {
    let active = 0;
    let waiting = 0;
    let attention = 0;
    for (const task of tasks) {
      const group = bucket(task.status);
      if (group === "active") active += 1;
      else if (group === "waiting") waiting += 1;
      else if (group === "failed") attention += 1;
    }
    return { total: tasks.length, active, waiting, attention };
  }, [tasks]);

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return tasks.filter((task) => {
      if (filter !== "all" && bucket(task.status) !== filter) return false;
      if (!needle) return true;
      return `${task.title} ${task.answer ?? ""} ${task.source}`.toLowerCase().includes(needle);
    });
  }, [tasks, query, filter]);

  return (
    <>
      <h1>Tasks</h1>
      <p className="subtle">Track work, review approvals and inspect what changed.</p>

      <Stats
        items={[
          { label: "Tasks", value: stats.total },
          { label: "Active", value: stats.active, tone: stats.active ? "accent" : undefined },
          { label: "Waiting on you", value: stats.waiting, tone: stats.waiting ? "warn" : undefined },
          { label: "Failed", value: stats.attention, tone: stats.attention ? "danger" : undefined },
        ]}
      />

      <form className="task-compose" onSubmit={async (event) => {
        event.preventDefault();
        if (creating || !title.trim()) return;
        setCreating(true);
        setCreateError("");
        try {
          await api.createTask({ title: title.trim() });
          setTitle("");
          setFilter("all");
          setQuery("");
          await load();
        } catch (err) {
          setCreateError(String(err));
        } finally {
          setCreating(false);
        }
      }}>
        <input aria-label="New task" disabled={creating} placeholder="Add a task, e.g. Prepare the weekly project report"
          value={title} onChange={(event) => setTitle(event.target.value)} />
        <button className="primary" disabled={creating || !title.trim()}>{creating ? "Adding…" : "+ Add task"}</button>
      </form>
      {createError && <div role="alert" className="notice notice--danger">{createError}</div>}
      {error && <div className="notice notice--danger">{error}</div>}

      <Toolbar
        query={query}
        onQuery={setQuery}
        placeholder="Search title, answer or source…"
        options={FILTERS}
        active={filter}
        onActive={(id) => setFilter(id as Filter)}
        count={filter === "all" && !query ? `${tasks.length} task${tasks.length === 1 ? "" : "s"}` : `${visible.length} of ${tasks.length}`}
      />

      {tasks.length === 0 && <div className="notice">No tasks yet.</div>}
      {tasks.length > 0 && visible.length === 0 && (
        <div className="notice">Nothing matches this filter.</div>
      )}

      <div className="record-list">
        {visible.map((task) => <TaskCard key={task.id} task={task} reload={load} />)}
      </div>
    </>
  );
}

function label(value: string) {
  if (value === "WAITING_APPROVAL") return "Awaiting approval";
  if (value === "WAITING_USER") return "Waiting on you";
  return value.toLowerCase().replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
}

function TaskCard({ task, reload }: { task: TaskRecord; reload: () => Promise<void> }) {
  const approval = useDobot((s) => s.approvals.find((a) => a.task_id === task.id && a.status === "PENDING"));
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [deleting, setDeleting] = useState(false);
  const group = bucket(task.status);
  const finished = ["done", "failed", "stopped"].includes(group);
  const verified = task.steps.filter((s) => s.verification?.verified).length;
  const done = task.steps.filter((s) => s.status === "COMPLETED").length;
  const current = task.steps.find((s) => ["RUNNING", "VERIFYING", "RETRYING", "WAITING_APPROVAL"].includes(s.status));
  const receipt = task.receipt;
  const writes = task.steps.flatMap((step) => {
    const output = fileOutput(step);
    return output ? [output] : [];
  });

  function action(name: string, run: (id: string) => Promise<unknown>, style = "") {
    return <button className={style} disabled={!!busy} onClick={async () => {
      setBusy(name);
      setError("");
      try {
        await run(task.id);
        await reload();
      } catch (err) {
        setError(String(err));
      } finally {
        setBusy("");
        setDeleting(false);
      }
    }}>{busy === name ? `${name}…` : name}</button>;
  }

  return (
    <article className={`record task-card task-card--${group}`}>
      <div className="task-line">
        <span className="task-tag">{label(task.status)}</span>
        <span className="record__meta">{task.source} · {when(task.updated_at ?? task.created_at)}</span>
        <div className="task-buttons">
          {task.status === "PENDING" && action("Run", api.runTask, "primary")}
          {task.status === "IN_PROGRESS" && action("Pause", api.pauseTask)}
          {task.status === "PAUSED" && action("Resume", api.resumeTask, "primary")}
          {!finished && task.status !== "RECOVERY_REQUIRED" && action("Stop", api.cancelTask, "danger")}
          {finished && !deleting && <button className="ghost" onClick={() => setDeleting(true)}>Delete</button>}
        </div>
      </div>
      <h2>{task.title || task.id}</h2>
      {deleting && <div className="task-prompt">
        Delete this task and its output controls? Files will stay on disk.
        <div className="task-line">
          <button disabled={!!busy} onClick={() => setDeleting(false)}>Keep task</button>
          {action("Delete task", api.deleteTask, "danger")}
        </div>
      </div>}
      {error && <div role="alert" className="notice notice--danger">{error}</div>}
      {task.error && <div className="task-issue">{task.error}</div>}
      {!finished && current && <div className="subtle">Current step · {current.description}</div>}
      {task.status === "WAITING_APPROVAL" && approval && (
        <ApprovalCard key={approval.id} approval={approval} onResolved={reload} />
      )}
      {task.answer && (task.answer.length > 280 ? (
        <details><summary>Read full answer</summary><div className="task-answer">{task.answer}</div></details>
      ) : <div className="task-answer">{task.answer}</div>)}
      {writes.map((file, i) => <FileResult key={file.output_id ?? i} taskId={task.id} file={file} finished={finished} />)}
      {receipt && (finished || task.status === "RECOVERY_REQUIRED") && (receipt.outputs.length > 0 || receipt.missing.length > 0) && <section className="task-receipt">
        <strong className={`task-outcome task-outcome--${receipt.status}`}>Receipt · {label(receipt.status)}</strong>
        {receipt.outputs.map((item, i) => <div className="task-fact" key={`${item.step_id}-${i}`}>
          <span className={`task-outcome task-outcome--${item.status}`}>{label(item.status)}</span>
          <div><b>{item.path ?? item.tool}</b>{item.detail && <div className="subtle">{item.detail.replaceAll("_", " ")}</div>}</div>
        </div>)}
        {receipt.missing.map((item, i) => <div key={i} className="task-issue">Missing · {item}</div>)}
      </section>}
      {task.steps.length > 0 && <details className="task-steps">
        <summary>{done} of {task.steps.length} {task.steps.length === 1 ? "step" : "steps"} complete · {verified} verified</summary>
        <ol>{task.steps.map((step) => <li key={step.id}>
          <div>{step.description || step.tool} <span className="subtle">· {label(step.status)}</span></div>
          {step.error && <div className="task-issue">{step.error}</div>}
          {step.verification?.checks?.map((check, i) => <div key={i} className={check.passed ? "subtle" : "task-issue"}>
            {check.passed ? "Passed" : "Failed"} · {label(check.name)}{check.detail && `: ${check.detail}`}
          </div>)}
        </li>)}</ol>
      </details>}
    </article>
  );
}

// Older task snapshots don't include an output ID. Show the change without
// inventing a way to reverse it or handing an arbitrary path to the backend.
interface FileOutput { path: string; output_id?: string; bytes?: number; replaced_existing?: boolean }
function fileOutput(step: TaskStepRecord): FileOutput | null {
  const { result } = step as TaskStepRecord & { result?: { ok?: boolean; output?: FileOutput } };
  if (step.tool !== "fs_write" || result?.ok !== true || typeof result.output?.path !== "string") return null;
  return result.output;
}

type Preview = { path: string; text: string; truncated: boolean } | { recovery_path: string };

function FileResult({ taskId, file, finished }: { taskId: string; file: FileOutput; finished: boolean }) {
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [confirm, setConfirm] = useState(false);
  const recovered = preview && "recovery_path" in preview ? preview.recovery_path : null;
  const canUndo = finished && file.replaced_existing === false;

  async function inspect(mode: "view" | "review" | "move") {
    if (busy || !file.output_id || (mode === "move" && !confirm)) return;
    const endpoint = `/tasks/${encodeURIComponent(taskId)}/outputs/${encodeURIComponent(file.output_id)}`;
    setBusy(true);
    setError("");
    setConfirm(false);
    setPreview(null);
    try {
      const response = mode === "move"
        ? await request<Preview>(`${endpoint}/undo`, { method: "POST", body: JSON.stringify({ confirm: true }) })
        : await request<Preview>(endpoint, { cache: "no-store" });
      if ("path" in response && response.path !== file.path) throw new Error("Output path does not match the task.");
      setPreview(response);
      setConfirm(mode === "review" && "path" in response);
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }

  return <section className="task-file" aria-busy={busy}>
    <div className="task-line">
      <div className="task-file-info">
        <div className="record__meta">{recovered ? "Moved to recovery" : file.replaced_existing ? "Overwritten · No undo" : file.replaced_existing === false ? "Created" : "Written"}
          {typeof file.bytes === "number" && ` · ${file.bytes.toLocaleString()} bytes`}</div>
        <bdi className="mono">{recovered ?? file.path}</bdi>
      </div>
      {file.output_id && !recovered && !confirm && <div className="task-buttons">
        <button disabled={busy} onClick={() => preview ? setPreview(null) : void inspect("view")}>
          {busy ? "Checking…" : preview ? "Close result" : "Open result"}
        </button>
        {canUndo && <button disabled={busy} onClick={() => void inspect("review")}>Undo</button>}
      </div>}
    </div>
    {error && <div role="alert" className="task-issue">{error}</div>}
    {preview && "text" in preview && !confirm && <>
      <pre>{preview.text || "(Empty file)"}</pre>
      {preview.truncated && <div className="subtle">Showing the first 64 KiB.</div>}
    </>}
    {confirm && canUndo && <div className="task-prompt">
      Move this file to a new Dobot Recovery folder beside it? Dobot checks for edits again before moving it.
      <div className="task-line">
        <button onClick={() => { setConfirm(false); setPreview(null); }}>Keep file</button>
        <button className="danger" onClick={() => void inspect("move")}>Move to recovery</button>
      </div>
    </div>}
  </section>;
}
