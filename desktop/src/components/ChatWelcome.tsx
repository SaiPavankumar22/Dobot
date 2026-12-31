import { IconChat, IconCrop, IconFile, IconGrid } from "./Icons";

const starters = [
  {
    icon: IconGrid,
    title: "Compare quotes",
    detail: "Rank offers against a budget",
    prompt: "Compare the supplier quotes I provide against my budget. Rank the options by total cost, cite each price and flag missing fees. Ask for any inputs you still need.",
  },
  {
    icon: IconFile,
    title: "Review a document",
    detail: "Find deadlines and action items",
    prompt: "Summarize the document I provide. List deadlines, owners and next steps, and flag anything unclear. If the document is missing, ask me to attach it.",
  },
  {
    icon: IconChat,
    title: "Draft a reply",
    detail: "Turn rough notes into an email",
    prompt: "Turn my notes into a short, friendly email with a clear next step. Draft only, do not send. My notes: ",
  },
  {
    icon: IconCrop,
    title: "Explain my screen",
    detail: "Select an area to ask about",
    prompt: "Explain what’s in this selection in plain language. What should I do next?",
    screen: true,
  },
];

/** An original line drawing, tinted by the current theme. */
export function ChatWelcome() {
  return (
    <div className="welcome">
      <svg viewBox="0 0 300 80" aria-hidden="true" fill="none" stroke="currentColor">
        {Array.from({ length: 19 }, (_, i) => (
          <path
            key={i}
            d={`M0 42 C65 42 75 ${-22 + i * 5} 133 ${39 + i} S215 ${-25 + i * 6} 250 ${28 + i} Q272 42 300 42`}
            opacity={0.24 + i * 0.03}
            strokeWidth="0.9"
          />
        ))}
      </svg>
      <h1>What can I help with?</h1>
    </div>
  );
}

export function ChatStarters({ onPick }: { onPick: (prompt: string, screen?: boolean) => void }) {
  return (
    <section className="starters" aria-label="Start with a prompt">
      {starters.map(({ icon: Icon, title, detail, prompt, screen }) => (
        <button key={title} onClick={() => onPick(prompt, screen)}>
          <Icon size={20} />
          <span><strong>{title}</strong><small>{detail}</small></span>
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" aria-hidden="true">
            <path d="M3 13 13 3M4 3h9v9" />
          </svg>
        </button>
      ))}
    </section>
  );
}
