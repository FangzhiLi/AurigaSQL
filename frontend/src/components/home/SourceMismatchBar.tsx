/** Shown under the composer when AurigaSQL thinks another source fits the question better. */
export function SourceMismatchBar(props: {
  selectedName: string;
  suggestedName: string;
  onUseSuggested: () => void;
  onKeepSelected: () => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-accent/30 bg-accent-soft/50 px-3 py-2 text-[12px] text-muted">
      <span>
        You may have selected the wrong database. AurigaSQL suggests{" "}
        <span className="font-semibold text-accent">{props.suggestedName}</span>.
      </span>
      <button
        type="button"
        onClick={props.onUseSuggested}
        className="rounded-full border border-accent/40 bg-card px-2.5 py-1 font-semibold text-accent transition hover:bg-hover"
      >
        Use suggested
      </button>
      <button
        type="button"
        onClick={props.onKeepSelected}
        className="rounded-full border border-line bg-card px-2.5 py-1 font-semibold text-muted transition hover:bg-hover hover:text-ink"
      >
        Keep {props.selectedName}
      </button>
    </div>
  );
}
