/** A muted one-line note above a round's result (a refused write, or the agent's own explanation). */
export function WriteNote({ text }: { text: string | null | undefined }) {
  if (!text) return null;
  return <p className="mb-1 whitespace-pre-wrap text-[12px] leading-relaxed text-faint">{text}</p>;
}
