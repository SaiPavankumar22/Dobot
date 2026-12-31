import { useState } from "react";
import { api, type KeyRecord } from "../services/api";
import { Switch } from "./Switch";
import "./providerPrivacy.css";

const categories = [
  ["reasoning", "Reasoning", "Messages, file text, recalled context and tool results, including text extracted from screens."],
  ["research", "Web research", "Search terms and page addresses. Deep research also needs Reasoning."],
  ["images", "Images & screens", "Raw attachments and screen captures for vision. Action review can also use these when allowed."],
  ["speech", "Speech", "Microphone audio for transcription, call history for replies and text for spoken playback."],
  ["memory", "Memory indexing", "Stored text and search terms for similarity matching. Restart after adding a new indexing key."],
  ["review", "Action review", "Proposed actions and their context for risk checks. Local rules always apply."],
] as const;

export interface PrivacyPolicy {
  allowed: string[];
  destinations: Record<string, string[]>;
  editable: boolean;
}

export function PrivacySummary({ policy }: { policy: PrivacyPolicy }) {
  const active = categories.filter(([id]) => policy.allowed.includes(id));
  return (
    <div className="privacy-summary">
      <strong>{active.length ? `Hybrid · ${active.length} allowed` : "Remote providers off"}</strong>
      <span className="subtle">
        {active.length ? active.map(([, label]) => label).join(" · ") : "No new requests to these providers."}
      </span>
    </div>
  );
}

const credentials = {
  reasoning: ["nebius", "Nebius"], research: ["tavily", "Tavily"], images: ["nebius", "Nebius"],
  speech: ["sarvam", "Sarvam"], memory: ["nebius", "Nebius"], review: ["novita", "Novita"],
} as const;

export function ProviderPrivacy({ policy, keys, onSaved }: {
  policy: PrivacyPolicy;
  keys: KeyRecord[];
  onSaved: (next: PrivacyPolicy) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function save(allowed: string[]) {
    setBusy(true);
    setError("");
    try {
      const { applied } = await api.updateSettings({ remote_processing: allowed, expected_privacy: policy });
      if (!Array.isArray(applied.remote_processing)) throw new Error("Reopen Settings to check the saved permissions.");
      onSaved({ ...policy, allowed: applied.remote_processing });
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section aria-labelledby="privacy-heading">
      <h2 id="privacy-heading">Provider privacy</h2>
      <div className="card privacy-panel" aria-busy={busy}>
        <div className="privacy-heading">
          <div role="status"><PrivacySummary policy={policy} /></div>
          {policy.editable && <button disabled={busy || !policy.allowed.length} onClick={() => void save([])}>Turn all off</button>}
        </div>
        <p className="subtle">Adding a key doesn’t grant permission. Choose what this backend may send on future requests, including background tasks. Browsing, downloads and external tools are separate.</p>
        {!policy.editable && <p className="subtle">The operator manages permissions on this shared backend.</p>}
        {error && <p role="alert" className="error">Could not confirm the change. {error}</p>}
        <div className="privacy-options">
          {categories.map(([id, label, detail]) => {
            const hosts = policy.destinations[id] ?? [];
            const enabled = policy.allowed.includes(id);
            const valid = hosts.length > 0 && hosts.every(Boolean);
            const [keyId, provider] = credentials[id];
            const missing = enabled && keys.some((key) => key.id === keyId && !key.set);
            return (
              <div className="privacy-option" key={id} data-allowed={enabled}>
                <Switch checked={enabled} label={label} disabled={busy || !policy.editable || (!valid && !enabled)}
                  onChange={(next) => void save(next ? [...policy.allowed, id] : policy.allowed.filter((item) => item !== id))} />
                <span className="subtle">{detail}</span>
                {missing && (
                  <button className="privacy-missing" onClick={() => document.getElementById("provider-keys")?.focus()}>
                    Add a {provider} key below
                  </button>
                )}
                <span className="mono">{valid ? hosts.join(" · ") : "Configure an HTTPS destination"}</span>
              </div>
            );
          })}
        </div>
      </div>
    </section>
  );
}
