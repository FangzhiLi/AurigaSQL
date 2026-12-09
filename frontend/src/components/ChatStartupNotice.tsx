import type { DataSource } from "../api/bff";
import type { Conversation } from "../state/types";
import { ErrorText } from "./ErrorText";

export function ChatStartupNotice({ conversation, onConfirmSource, onNewChat }: {
  conversation: Conversation;
  onConfirmSource: (source: DataSource) => void;
  onNewChat: () => void;
}) {
  if (conversation.status === "error") {
    return (
      <section role="alert" className="rounded-2xl border border-danger bg-danger-soft p-4 text-[13px] text-danger">
        <p className="font-semibold">Could not start this chat</p>
        <p className="mt-1 whitespace-pre-wrap break-words"><ErrorText text={conversation.error ?? ""} /></p>
        <button
          type="button"
          onClick={onNewChat}
          className="mt-3 rounded-full border border-danger/40 bg-card px-3 py-1 font-semibold hover:bg-hover"
        >
          New chat
        </button>
      </section>
    );
  }

  const mismatch = conversation.sourceMismatch;
  if (!mismatch) return null;
  return (
    <section className="flex flex-wrap items-center gap-2 rounded-2xl border border-accent/30 bg-card px-3 py-2 text-[13px] text-muted">
      <span>
        You may have selected the wrong database. AurigaSQL suggests{" "}
        <span className="font-semibold text-accent">{mismatch.suggestedSource.display_name}</span>.
      </span>
      <button
        type="button"
        onClick={() => onConfirmSource(mismatch.suggestedSource)}
        className="rounded-full border border-accent/40 bg-card px-2.5 py-1 font-semibold text-accent hover:bg-hover"
      >
        Use suggested
      </button>
      <button
        type="button"
        onClick={() => onConfirmSource(mismatch.selectedSource)}
        className="rounded-full border border-line bg-card px-2.5 py-1 font-semibold hover:bg-hover hover:text-ink"
      >
        Keep {mismatch.selectedSource.display_name}
      </button>
    </section>
  );
}
