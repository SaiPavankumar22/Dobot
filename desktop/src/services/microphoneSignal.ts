// Dot, chat and panel live in separate WebViews. Only share the activity bit,
// never the stream, transcript, device label or recording level. Short leases
// let a crashed/closed sender disappear without leaving a stuck microphone icon.
import { useEffect, useState } from "react";

const name = "dobot-mic-active";
function openChannel() {
  try { return new BroadcastChannel(name); } catch { return null; }
}

export function signalMicrophone(stream: MediaStream) {
  const channel = openChannel();
  if (!channel) return () => {};
  const id = crypto.randomUUID?.() ?? `${Date.now()}-${Math.random()}`;
  const send = () => channel.postMessage({ id, active: stream.getAudioTracks().some(
    (track) => track.readyState === "live" && track.enabled && !track.muted,
  ) });
  channel.onmessage = ({ data }) => { if (data === "check") send(); };
  send();
  const timer = window.setInterval(send, 1200);
  return () => {
    window.clearInterval(timer);
    channel.postMessage({ id, active: false });
    channel.close();
  };
}

export function useMicrophoneActive() {
  const [active, setActive] = useState(false);
  useEffect(() => {
    const channel = openChannel();
    if (!channel) return;
    const leases = new Map<string, number>();
    function remove(id: string) {
      window.clearTimeout(leases.get(id));
      leases.delete(id);
      setActive(leases.size > 0);
    }
    channel.onmessage = ({ data }) => {
      if (typeof data?.id !== "string") return;
      if (!data.active) { remove(data.id); return; }
      window.clearTimeout(leases.get(data.id));
      leases.set(data.id, window.setTimeout(() => remove(data.id), 4500));
      setActive(true);
    };
    channel.postMessage("check");
    return () => {
      channel.close();
      leases.forEach((timer) => window.clearTimeout(timer));
    };
  }, []);
  return active;
}
