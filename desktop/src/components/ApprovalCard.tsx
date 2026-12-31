// Approvals are where trust is earned. The card shows what will happen, at what risk, and with the
// concrete preview the tool computed (file counts, recipients) — never a vague "allow action?".
//
// When the step was refused because the target sits outside Dobot's workspace, the card becomes a
// permission question with two honest answers: allow once (this attempt only) or always allow
// (remembered per folder, revocable on the Security page).
//
// Editable fields: the user can change path/command/URL before approving so a slightly wrong plan
// can be corrected on the spot rather than rejected and restarted.

import { useState } from "react";
import "./ApprovalCard.css";
import { useDobot } from "../store/dobotStore";
import type { ApprovalRecord, GrantInfo } from "../types";

/** Param keys that are safe to expose as editable text inputs. */
const EDITABLE_KEYS = ["path", "command", "url", "query", "name", "target", "message"];

function getEditableParams(params: Record<string, unknown>): Record<string, string> {
  const out: Record<string, string> = {};
  for (const key of EDITABLE_KEYS) {
    if (key in params && params[key] !== undefined && params[key] !== null) {
      out[key] = String(params[key]);
    }
  }
  return out;
}

export function ApprovalCard({ approval, onResolved }: {
  approval: ApprovalRecord;
  onResolved?: () => Promise<void>;
}) {
  const [error, setError] = useState("");
  const decide = useDobot((state) => state.decide);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [showNote, setShowNote] = useState(false);
  const [showEdit, setShowEdit] = useState(false);

  const params = (approval.payload?.params ?? {}) as Record<string, unknown>;
  const [edits, setEdits] = useState<Record<string, string>>(() => getEditableParams(params));

  const grant = approval.payload?.grant as GrantInfo | undefined;
  // A folder grant is tied to the specific location in this preview.
  const hasEditableFields = !grant && Object.keys(getEditableParams(params)).length > 0;
  const targets = ["path", "source", "destination", "recipient", "to", "url", "command", "target"]
    .filter((key) => typeof params[key] === "string");

  const dirtyEdits = Object.fromEntries(
    Object.entries(edits).filter(([key, value]) => value !== String(params[key] ?? "")),
  );
  const hasEdits = Object.keys(dirtyEdits).length > 0;

  async function resolve(decision: "approve" | "reject", scope: "once" | "lifetime" = "once") {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      if (decision === "approve" && hasEdits) {
        await decide(approval.id, "edit", note, dirtyEdits, scope);
      } else {
        await decide(approval.id, decision, note, undefined, scope);
      }
      // The shared store handles API errors internally; keep the pending card actionable.
      const state = useDobot.getState();
      if (state.lastError && state.approvals.some((item) => item.id === approval.id)) {
        setError(state.lastError);
      }
      await onResolved?.();
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="approval" aria-busy={busy}>
      <div className="approval__eyebrow">Next approval · {approval.action}</div>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <div className="approval__title">{approval.description}</div>
        <span className={`risk risk--${approval.risk}`}>{approval.risk}</span>
      </div>
      {targets.map((key) => <div className="approval__target" key={key}>
        <span>{key}</span><bdi className="mono">{dirtyEdits[key] ?? String(params[key])}</bdi>
      </div>)}
      {approval.action === "fs_write" && <div className="approval__hint">
        {params.overwrite ? "Can replace an existing file. Overwrites cannot be undone."
          : "Create only. Undo is available for unchanged new files with a saved output record."}
      </div>}
      {approval.action === "fs_write" && typeof params.content === "string" && (
        <details className="approval__content">
          <summary>Review file contents · {params.content.length.toLocaleString()} characters</summary>
          <pre>{params.content || "(Empty file)"}</pre>
        </details>
      )}
      {!hasEdits && approval.preview.length > 0 && (
        <ul>
          {approval.preview.map((line, index) => (
            <li key={index}>{line}</li>
          ))}
        </ul>
      )}
      {(approval.payload.reasons as string[] | undefined)?.slice(0, 2).map((reason, index) => (
        <div key={index} className="mono" style={{ color: "var(--text-dim)" }}>
          why: {reason}
        </div>
      ))}
      {grant && (
        <div className="notice notice--warn" style={{ marginTop: 8 }}>
          <strong>This is outside Dobot's usual workspace.</strong>
          <div className="subtle" style={{ marginTop: 2 }}>
            {grant.reason ?? "Target path is outside the allowed workspace roots"}
            {" — "}
            <span className="mono">{grant.roots.join(", ")}</span>
            <br />
            <strong>Allow once</strong> runs this attempt only.{" "}
            <strong>Always allow</strong> remembers this folder so Dobot stops asking — you can
            revoke it any time on the Security page.
          </div>
        </div>
      )}

      {/* Editable params panel — only shown when the tool has recognisable fields */}
      {showEdit && hasEditableFields && (
        <div style={{ marginTop: 8, display: "flex", flexDirection: "column", gap: 6 }}>
          {Object.keys(edits).map((key) => (
            <label key={key} style={{ display: "flex", flexDirection: "column", gap: 2 }}>
              <span className="mono" style={{ color: "var(--text-dim)", fontSize: "0.8em" }}>{key}</span>
              <input
                disabled={busy}
                value={edits[key]}
                onChange={(e) => setEdits((prev) => ({ ...prev, [key]: e.target.value }))}
                style={{ fontFamily: "monospace" }}
              />
            </label>
          ))}
          {hasEdits && (
            <div className="mono" style={{ color: "var(--text-dim)", fontSize: "0.8em" }}>
              The original preview no longer applies. Submit your changes for a new review.
            </div>
          )}
        </div>
      )}

      {showNote && (
        <input
          disabled={busy}
          aria-label="Activity log note"
          placeholder="Note for the activity log (optional)"
          value={note}
          onChange={(event) => setNote(event.target.value)}
          style={{ marginTop: 8 }}
        />
      )}
      {error && <div role="alert" className="notice notice--danger">{error}</div>}
      <div className="approval__actions">
        {grant ? (
          <>
            <button className="primary" disabled={busy} onClick={() => resolve("approve", "once")}>
              Allow once
            </button>
            <button className="primary" disabled={busy} onClick={() => resolve("approve", "lifetime")}>
              Always allow
            </button>
          </>
        ) : (
          <button className="primary" disabled={busy} onClick={() => resolve("approve")}>
            {hasEdits ? "Submit edits" : "Approve once"}
          </button>
        )}
        <button className="danger" disabled={busy} onClick={() => resolve("reject")}>
          Reject
        </button>
        {hasEditableFields && (
          <button className="ghost" disabled={busy} onClick={() => { setShowEdit(!showEdit); setEdits(getEditableParams(params)); }}>
            {showEdit ? "Discard edits" : "Edit details"}
          </button>
        )}
        <button className="ghost" disabled={busy} onClick={() => setShowNote((value) => !value)}>
          {showNote ? "Hide note" : "Add note"}
        </button>
      </div>
    </div>
  );
}
