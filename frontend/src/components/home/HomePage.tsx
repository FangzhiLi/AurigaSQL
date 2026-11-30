import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { bff, type DemoGroupId, type DataSource, type TaskItem } from "../../api/bff";
import { useModels } from "../../state/modelContext";
import type { Conversation, QueryMode } from "../../state/types";
import { HomeSidebar } from "./HomeSidebar";
import { HomeHero } from "./HomeHero";
import { HomeComposer } from "./HomeComposer";
import { DataSourcePill } from "./DataSourcePill";
import { SourceMismatchBar } from "./SourceMismatchBar";
import { SourceSchemaStrip } from "./SourceSchemaStrip";
import { deleteConnectionMessage, disconnectDemoGroupMessage, resolveSelectedSource } from "../../lib/dataSourceActions";
import { revealSidebarTab } from "../../lib/sidebarTab";
import { filterSampleTasks, QuestionCards } from "./QuestionCards";
import { ChatHeader } from "../ChatHeader";
import { TemporaryChatControl } from "../TemporaryChatControl";
import { PendingChatMain } from "../result/PendingChatMain";

type SourceMismatch = {
  query: string;
  selectedSource: DataSource;
  suggestedSource: DataSource;
  reason: string;
};

type PendingChat = {
  title: string;
  database?: string;
  showChatPreview?: boolean;
};

const AUTO_MATCH_MANUAL_SELECT_HINT =
  "Auto match could not choose a database. Please select a data source manually, then send again.";

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export function HomePage(props: {
  conversations: Conversation[];
  activeId: string | null;
  temporaryChat: boolean;
  onToggleTemporaryChat?: () => void;
  onNewFlow: () => void;
  onOpen: (id: string) => void;
  onDeleteConversation: (id: string) => void;
  onSubmitChat: (query: string, selectedSource: DataSource | null) => Promise<void>;
  onStartTemporaryChat: (source: DataSource, query: string, signal: AbortSignal, getMode: () => QueryMode) => Promise<void>;
  onOpenCanvas: (source: DataSource | null) => void;
  selectedDataSource?: DataSource | null;
  selectedSourceToken?: number;
  onDisconnectDemoGroup: (groupId: DemoGroupId) => Promise<void>;
  onOpenConnections?: () => void;
  onOpenLlmConfig: () => void;
  dataConnectionVersion?: number;
}) {
  const { selectedId: modelId } = useModels();
  const [sources, setSources] = useState<DataSource[]>(() => props.selectedDataSource ? [props.selectedDataSource] : []);
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [selectedSourceId, setSelectedSourceId] = useState<string | null>(props.selectedDataSource?.id ?? null);
  // Source chosen by picking a sample question. It must not narrow the sample list,
  // or the cards the user was browsing would be swapped out from under them.
  const [samplePickedSourceId, setSamplePickedSourceId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [hint, setHint] = useState<string | null>(null);
  const [sourceMismatch, setSourceMismatch] = useState<SourceMismatch | null>(null);
  const [pendingChat, setPendingChat] = useState<PendingChat | null>(null);
  const [pendingMode, setPendingMode] = useState<QueryMode>("agent");
  const startControllerRef = useRef<{ controller: AbortController; mode: QueryMode } | null>(null);
  const appliedSelectionTokenRef = useRef<number | undefined>(undefined);
  const busy = pendingChat !== null;
  const selectedSource = resolveSelectedSource(sources, selectedSourceId);
  const connectedSourceIds = new Set(sources.filter((source) => source.ready).map((source) => source.id));
  const visibleTasks = tasks.filter((task) => connectedSourceIds.has(task.source_id));
  const sampleFilterSource = selectedSource && selectedSource.id !== samplePickedSourceId ? selectedSource : null;
  const { tasks: sampleTasks, filteredBySourceName } = filterSampleTasks(visibleTasks, sampleFilterSource);

  async function refreshSources(selectId?: string | null) {
    const response = await bff.dataSources();
    setSources(response.sources);
    setSelectedSourceId((current) => {
      if (selectId) return selectId;
      if (current && response.sources.some((source) => source.id === current && source.ready)) return current;
      return null;
    });
    return response.sources;
  }

  function selectSource(source: DataSource) {
    if (!source.ready) return;
    // Picking the suggested source in the sidebar is the same as "Use suggested".
    if (sourceMismatch && source.id === sourceMismatch.suggestedSource.id) {
      void startPendingMismatch(source);
      return;
    }
    setSelectedSourceId(source.id);
    setSamplePickedSourceId(null);
    setSourceMismatch(null);
  }

  async function sourceForQuery(query: string, signal: AbortSignal): Promise<{ source: DataSource; mismatch: SourceMismatch | null }> {
    let resolved: Awaited<ReturnType<typeof bff.resolveDataSource>>;
    try {
      resolved = await bff.resolveDataSource(query, modelId, signal, true);
    } catch (error) {
      if (signal.aborted) throw error;
      if (selectedSource) return { source: selectedSource, mismatch: null };
      throw new Error(AUTO_MATCH_MANUAL_SELECT_HINT);
    }
    if (selectedSource) {
      if (resolved.source.id !== selectedSource.id) {
        return {
          source: selectedSource,
          mismatch: {
            query,
            selectedSource,
            suggestedSource: resolved.source,
            reason: resolved.reason,
          },
        };
      }
      return { source: selectedSource, mismatch: null };
    }
    return { source: resolved.source, mismatch: null };
  }

  async function runPendingStart(
    pending: PendingChat,
    start: (startup: { controller: AbortController; mode: QueryMode }) => Promise<void>,
  ) {
    if (startControllerRef.current) return;
    const startup = { controller: new AbortController(), mode: "agent" as QueryMode };
    const { controller } = startup;
    startControllerRef.current = startup;
    setPendingMode("agent");
    setPendingChat(pending);
    setHint(null);
    try {
      await start(startup);
    } catch (error) {
      if (!controller.signal.aborted) setHint(errorMessage(error));
    } finally {
      if (startControllerRef.current === startup) {
        startControllerRef.current = null;
        setPendingChat(null);
      }
    }
  }

  async function startPendingMismatch(source: DataSource) {
    if (!sourceMismatch) return;
    await runPendingStart({ title: sourceMismatch.query, database: source.display_name }, async (startup) => {
      const { signal } = startup.controller;
      setSourceMismatch(null);
      await props.onStartTemporaryChat(source, sourceMismatch.query, signal, () => startup.mode);
      if (!signal.aborted) setSelectedSourceId(source.id);
    });
  }

  function selectAutoSource() {
    setSelectedSourceId(null);
    setSamplePickedSourceId(null);
    setSourceMismatch(null);
  }

  useEffect(() => {
    if (props.selectedSourceToken !== undefined) {
      if (appliedSelectionTokenRef.current === props.selectedSourceToken) return;
      appliedSelectionTokenRef.current = props.selectedSourceToken;
      if (props.selectedDataSource?.id) {
        setSelectedSourceId(props.selectedDataSource.id);
        setSamplePickedSourceId(null);
        setSourceMismatch(null);
      }
      return;
    }
    if (props.selectedDataSource?.id) {
      setSelectedSourceId(props.selectedDataSource.id);
      setSamplePickedSourceId(null);
      setSourceMismatch(null);
    }
  }, [props.selectedSourceToken, props.selectedDataSource?.id]);

  useEffect(() => {
    refreshSources()
      .catch(() =>
        setHint("Cannot reach backend — run: bash backend/scripts/start_services.sh"),
      );
  }, [props.dataConnectionVersion]);

  useEffect(() => {
    bff.tasks(1000).then((r) => setTasks(r.tasks)).catch(() => {}); // dataset has ~300 tasks; default 200 dropped later DBs
  }, []);

  useEffect(() => () => {
    const pending = startControllerRef.current;
    pending?.controller.abort();
    startControllerRef.current = null;
  }, []);

  async function handleSend() {
    const query = draft.trim();
    if (!query || busy) return;
    if (!modelId) {
      toast.error("Select a model before asking a question", {
        id: "model-not-selected",
        action: { label: "Select model", onClick: props.onOpenLlmConfig },
      });
      return;
    }

    if (!sources.some((source) => source.ready)) {
      toast.error("Connect data before asking a question", {
        id: "data-not-connected",
        action: props.onOpenConnections
          ? { label: "Connect data", onClick: props.onOpenConnections }
          : undefined,
      });
      // Sources exist but none is ready: show them, with their reasons and Reconnect.
      if (sources.length > 0) revealSidebarTab("data");
      return;
    }

    if (!props.temporaryChat) {
      await props.onSubmitChat(query, selectedSource);
      return;
    }

    const pending = {
      title: query,
      database: selectedSource?.display_name,
      showChatPreview: !selectedSource,
    };
    await runPendingStart(pending, async (startup) => {
      const { signal } = startup.controller;
      const { source, mismatch } = await sourceForQuery(query, signal);
      if (signal.aborted) return;
      if (mismatch) {
        setSourceMismatch(mismatch);
        return;
      }
      setSourceMismatch(null);
      setPendingChat({ ...pending, database: source.display_name });
      await props.onStartTemporaryChat(source, query, signal, () => startup.mode);
    });
  }

  function handlePauseStart() {
    startControllerRef.current?.controller.abort();
    startControllerRef.current = null;
    setPendingChat(null);
  }

  async function handleDeleteConnection(source: DataSource) {
    if (!source.connection_id) return;
    const confirmed = window.confirm(deleteConnectionMessage(source, false));
    if (!confirmed) return;
    try {
      await bff.deleteDatabaseConnection(source.connection_id);
      await refreshSources(selectedSourceId === source.id ? null : undefined);
    } catch (error) {
      setHint(`Failed to delete connection: ${errorMessage(error)}`);
    }
  }

  async function handleDisconnectDemoGroup(groupId: DemoGroupId) {
    const confirmed = window.confirm(disconnectDemoGroupMessage(groupId));
    if (!confirmed) return;
    try {
      await props.onDisconnectDemoGroup(groupId);
    } catch (error) {
      setHint(`Failed to disconnect data source: ${errorMessage(error)}`);
    }
  }

  function handleModeChange(mode: QueryMode) {
    const pending = startControllerRef.current;
    if (pending) {
      pending.mode = mode;
      setPendingMode(mode);
      return;
    }
    if (mode !== "workspace") return;
    handlePauseStart();
    props.onOpenCanvas(selectedSource);
  }

  function toggleTemporaryChat() {
    if (props.temporaryChat) {
      handlePauseStart();
      setDraft("");
    }
    setHint(null);
    setSourceMismatch(null);
    props.onToggleTemporaryChat?.();
  }

  return (
    <div className="app-shell-bg flex h-screen w-screen overflow-hidden text-ink">
      <HomeSidebar
        conversations={props.conversations}
        activeSection="chat"
        activeConversationId={props.activeId}
        onNewFlow={() => {
          handlePauseStart();
          setDraft("");
          props.onNewFlow();
        }}
        onOpen={props.onOpen}
        onDeleteConversation={props.onDeleteConversation}
        dataSources={sources}
        selectedDataSourceId={selectedSource?.id ?? null}
        suggestedDataSourceId={sourceMismatch?.suggestedSource.id ?? null}
        onSelectDataSource={selectSource}
        onSelectAutoDataSource={selectAutoSource}
        onDeleteDataSource={handleDeleteConnection}
        onDisconnectDemoGroup={handleDisconnectDemoGroup}
        onOpenLlmConfig={props.onOpenLlmConfig}
      />
      {pendingChat?.showChatPreview ? (
        <PendingChatMain
          title={pendingChat.title}
          database={pendingChat.database}
          onStop={handlePauseStart}
          mode={pendingMode}
          onModeChange={handleModeChange}
          onToggleTemporaryChat={props.temporaryChat ? toggleTemporaryChat : undefined}
        />
      ) : (
        <main className="flex min-w-0 flex-1 flex-col">
          <ChatHeader alignToComposer mode={busy ? pendingMode : "agent"} onModeChange={handleModeChange}>
            {props.onToggleTemporaryChat && (
              <TemporaryChatControl
                active={props.temporaryChat}
                onToggle={toggleTemporaryChat}
                disabled={busy && !props.temporaryChat}
              />
            )}
          </ChatHeader>
          <div className="min-h-0 flex-1 overflow-y-auto px-6 pb-6 sm:px-8 lg:px-12">
            <div className="mx-auto flex w-full max-w-4xl flex-col pt-3 sm:pt-5">
              <div className="mb-6">
                <HomeHero variant="default" />
              </div>
              <div className="w-full space-y-4">
                <div className="relative w-full">
                  <HomeComposer
                    value={draft}
                    onChange={(value) => {
                      setDraft(value);
                      // The suggestion was about the question as sent; editing it drops the prompt.
                      if (sourceMismatch && value.trim() !== sourceMismatch.query) setSourceMismatch(null);
                    }}
                    onSend={handleSend}
                    onStop={handlePauseStart}
                    mode="agent"
                    onModeChange={handleModeChange}
                    busy={busy}
                    hint={hint}
                    onOpenLlmConfig={props.onOpenLlmConfig}
                    placeholder={selectedSource ? `Ask anything about ${selectedSource.display_name}...` : undefined}
                    footerStart={
                      <DataSourcePill
                        source={selectedSource}
                        onClear={selectAutoSource}
                        onReveal={() => revealSidebarTab("data")}
                      />
                    }
                  />
                </div>
                {sourceMismatch && (
                  <SourceMismatchBar
                    selectedName={sourceMismatch.selectedSource.display_name}
                    suggestedName={sourceMismatch.suggestedSource.display_name}
                    onUseSuggested={() => void startPendingMismatch(sourceMismatch.suggestedSource)}
                    onKeepSelected={() => void startPendingMismatch(sourceMismatch.selectedSource)}
                  />
                )}
                {selectedSource && (
                  <SourceSchemaStrip
                    source={selectedSource}
                    onOpenInCanvas={() => {
                      handlePauseStart();
                      props.onOpenCanvas(selectedSource);
                    }}
                  />
                )}
              </div>
              <div className="mt-6 w-full transition-all duration-300 ease-out">
                <QuestionCards
                  tasks={sampleTasks}
                  sources={sources}
                  filteredBySourceName={filteredBySourceName}
                  noDataConnected={connectedSourceIds.size === 0}
                  onConnectData={props.onOpenConnections}
                  onSelectAuto={selectAutoSource}
                  onPick={(t) => {
                    setDraft(t.amb_user_query);
                    const matched = sources.find((source) => source.id === t.source_id && source.ready);
                    if (matched) {
                      setSelectedSourceId(matched.id);
                      // Only keep the list unfiltered if the user hadn't narrowed it to this source themselves.
                      if (!sampleFilterSource) setSamplePickedSourceId(matched.id);
                      setSourceMismatch(null);
                    }
                  }}
                />
              </div>
            </div>
          </div>
        </main>
      )}
    </div>
  );
}
