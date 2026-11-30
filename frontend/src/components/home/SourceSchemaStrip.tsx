import { useEffect, useState } from "react";
import { bff, type DataSource } from "../../api/bff";
import { createPersistedChoice } from "../../lib/persistedChoice";
import { SchemaStripView } from "./SchemaStripView";

/** Whether the home schema strip is collapsed. Remembered per browser. */
export const schemaStripCollapsed = createPersistedChoice("aurigasql-schema-strip", ["open", "collapsed"], "open");

/** The picked source's tables under the home composer. Loads the schema per source and
 *  ignores answers for a source that is no longer picked. */
export function SourceSchemaStrip(props: { source: DataSource; onOpenInCanvas?: () => void }) {
  const [schemaText, setSchemaText] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const collapsed = schemaStripCollapsed.use() === "collapsed";

  useEffect(() => {
    let cancelled = false;
    setSchemaText(null);
    setError(null);
    setLoading(true);
    bff
      .databaseSchema(props.source.id)
      .then((response) => {
        if (!cancelled) setSchemaText(response.schema);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [props.source.id]);

  return (
    <SchemaStripView
      source={props.source}
      schemaText={schemaText}
      loading={loading}
      error={error}
      collapsed={collapsed}
      onToggle={() => schemaStripCollapsed.set(collapsed ? "open" : "collapsed")}
      onOpenInCanvas={props.onOpenInCanvas}
    />
  );
}
