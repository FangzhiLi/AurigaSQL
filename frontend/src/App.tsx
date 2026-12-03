import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { toast } from "sonner";
import { HomePage } from "./components/home/HomePage";
import { WorkspaceSetupPage } from "./components/workspace/WorkspaceSetupPage";
import { CanvasPage } from "./components/canvas/CanvasPage";
import { AgentResultPage } from "./components/result/AgentResultPage";
import { SettingsModal } from "./components/settings/SettingsModal";
import { SettingsContext, type OpenSettings, type SettingsTab } from "./state/settingsContext";
import { reducer } from "./state/reducer";
import { initialState, type QueryMode } from "./state/types";
import { useChat } from "./state/useChat";
import { useCompletionNotifications } from "./state/useCompletionNotifications";
import { bff, type DemoGroupId, type DataSource, type ModelInfo } from "./api/bff";
import { ModelContext } from "./state/modelContext";
import { loadAppState, saveAppState } from "./state/persistence";
import { conversationWorkId } from "./lib/conversationHistory";
import { buildBranchParentContext } from "./lib/branchContext";
import type { Conversation } from "./state/types";
import type { BranchTarget } from "./components/canvas/CanvasComposer";
import type { CanvasToneId } from "./lib/canvasTones";
import { SidebarWidthContext } from "./state/sidebarWidthContext";
import { confirmAndDeleteConnection, disconnectDemoGroupMessage, resetSourceFlow } from "./lib/dataSourceActions";

const CANVAS_TRANSITION_MS = 520;
const AUTO_MATCH_MANUAL_SELECT_HINT =
  "Auto match could not choose a database. Please select a data source manually, then send again.";
type CanvasTransitionPhase = "enter" | "exit" | null;
type TemporarySession = { workId: string; controller: AbortController };
type ChatStartup = { controller: AbortController; confirmSource?: (source: DataSource) => void };
type CanvasSourceMismatch = {
  query: string;
  branchTarget: BranchTarget | null;
  parentContext?: string;
  canvasTone?: CanvasToneId;
  selectedSource: DataSource;
  suggestedSource: DataSource;
  reason: string;
};

function createCanvasWorkId() {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return `canvas_${crypto.randomUUID()}`;
  }
  return `canvas_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
}

function createTemporarySession(): TemporarySession {
  return { workId: createCanvasWorkId(), controller: new AbortController() };
}

function canvasWorkIdForStart(
  conversations: Conversation[],
  currentCanvasWorkId: string | null,
  branchTarget?: BranchTarget | null,
) {
  if (branchTarget) {
    const parent = conversations.find((conversation) => conversation.id === branchTarget.parentThreadId);
    return parent ? conversationWorkId(conversations, parent) : branchTarget.parentThreadId;
  }
  return currentCanvasWorkId ?? createCanvasWorkId();
}

export default function App() {
  const [state, dispatch] = useReducer(reducer, initialState, loadAppState);
  const stateRef = useRef(state);
  stateRef.current = state;
  const getConversation = useCallback((id: string) => stateRef.current.conversations.find((c) => c.id === id), []);
  // An applied write or a revert changes a demo source's change count: reload the sources everywhere.
  const chat = useChat(dispatch, getConversation, () => setDataConnectionVersion((version) => version + 1));
  const startingChats = useRef(new Map<string, ChatStartup>());
  const [temporaryChatEnabled, setTemporaryChatEnabled] = useState(false);
  const [temporarySession, setTemporarySession] = useState<TemporarySession | null>(null);
  const temporaryChat = temporarySession !== null;
  const [workspaceSource, setWorkspaceSource] = useState<DataSource | null>(null);
  const [workspaceSources, setWorkspaceSources] = useState<DataSource[]>([]);
  const [canvasSourceMismatch, setCanvasSourceMismatch] = useState<CanvasSourceMismatch | null>(null);
  const [canvasTransitionPhase, setCanvasTransitionPhase] = useState<CanvasTransitionPhase>(null);
  const [workspaceResetToken, setWorkspaceResetToken] = useState(0);
  const canvasTransitionTimeoutRef = useRef<number | null>(null);

  // App-wide model selection (shared by the home picker + canvas/result bylines).
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [modelId, setModelId] = useState<string>("");
  const [settingsTab, setSettingsTab] = useState<SettingsTab | null>(null);
  const [settingsAddModel, setSettingsAddModel] = useState(false);
  const [settingsConnectionId, setSettingsConnectionId] = useState<string | null>(null);
  // Every model entry point (picker, gear, "Select a model" toast) opens Settings → Models.
  const openSettings: OpenSettings = (tab, options) => {
    setSettingsAddModel(Boolean(options?.addModel));
    setSettingsConnectionId(options?.connectionId ?? null);
    setSettingsTab(tab ?? "general");
  };
  const [dataConnectionVersion, setDataConnectionVersion] = useState(0);
  const [dataSelectionToken, setDataSelectionToken] = useState(0);

  async function refreshModels(preferredModelId?: string) {
    const r = await bff.models();
    setModels(r.models);
    setModelId((prev) => {
      if (preferredModelId && r.models.some((m) => m.id === preferredModelId && m.available)) {
        return preferredModelId;
      }
      const stillValid = prev && r.models.some((m) => m.id === prev && m.available);
      if (stillValid) return prev;
      const defaultModel = r.default && r.models.some((m) => m.id === r.default && m.available) ? r.default : "";
      return defaultModel || r.models.find((m) => m.available)?.id || "";
    });
  }

  useEffect(() => {
    refreshModels().catch(() => {}); // picker just shows the fallback label if /models is unreachable
    bff.temporaryChatEnabled().then(setTemporaryChatEnabled).catch(() => {});
  }, []);

  async function refreshWorkspaceSources() {
    const response = await bff.dataSources();
    setWorkspaceSources(response.sources);
    setWorkspaceSource((current) => {
      if (!current) return null;
      return response.sources.find((source) => source.id === current.id && source.ready) ?? null;
    });
    return response.sources;
  }

  useEffect(() => {
    refreshWorkspaceSources().catch(() => {});
  }, [dataConnectionVersion]);

  const connectedSidebarSources = workspaceSources;

  useEffect(() => {
    return () => {
      if (canvasTransitionTimeoutRef.current !== null) window.clearTimeout(canvasTransitionTimeoutRef.current);
    };
  }, []);

  useEffect(() => {
    saveAppState(state, temporaryChat);
  }, [state, temporaryChat]);

  useEffect(() => {
    state.conversations
      .filter(
        (conversation) =>
          !conversation.provisional && !conversation.id.startsWith("local_") &&
          (conversation.status === "starting" ||
            conversation.status === "active" ||
            conversation.status === "waiting_user"),
      )
      .forEach((conversation) => chat.subscribe(conversation.id, conversation.rawEvents.length - 1));
  }, [chat.subscribe, state.conversations]);

  const activeConversation = state.conversations.find((c) => c.id === state.activeId) ?? null;
  // Opening (or reloading into) a conversation on a writable source rebuilds its write cards.
  const activeSourceType = activeConversation?.source?.source_type;
  const activeWritableId =
    activeConversation && (activeSourceType === "test_write" || activeSourceType === "demo") ? activeConversation.id : null;
  useEffect(() => {
    if (activeWritableId) void chat.syncWrites(activeWritableId);
  }, [activeWritableId, chat.syncWrites]);
  useEffect(() => {
    if (!temporarySession) return;
    const onPageHide = (event: PageTransitionEvent) => {
      if (event.persisted) return;
      temporarySession.controller.abort();
      for (const conversation of state.conversations) {
        if (conversation.temporary) void bff.cleanup(conversation.id, true).catch(() => {});
      }
    };
    window.addEventListener("pagehide", onPageHide);
    return () => window.removeEventListener("pagehide", onPageHide);
  }, [temporarySession, state.conversations]);

  function discardTemporaryChat() {
    if (!temporarySession) return;
    temporarySession.controller.abort();
    setTemporarySession(null);
    setCanvasSourceMismatch(null);
    for (const conversation of state.conversations) {
      if (conversation.temporary) void chat.deleteConversation(conversation.id);
    }
  }

  function newFlow() {
    discardTemporaryChat();
    if (activeConversation?.provisional && activeConversation.status === "error") {
      discardSubmittedChat(activeConversation.id);
    }
    dispatch({ type: "NEW_FLOW" });
  }
  const startTemporaryHomeChat = (
    source: DataSource,
    query: string,
    signal: AbortSignal,
    getMode: () => QueryMode,
  ) => chat.startConversation(source, query, "agent", modelId, null, undefined, signal, {
    temporary: true,
    canvasWorkId: temporarySession?.workId,
    getMode,
  });

  function failChatStartup(id: string, controller: AbortController, error: unknown) {
    startingChats.current.delete(id);
    if (controller.signal.aborted) return;
    dispatch({ type: "CONV_ERROR", id, message: error instanceof Error ? error.message : String(error) });
  }

  async function createSubmittedChat(
    id: string,
    query: string,
    source: DataSource,
    model: string,
    controller: AbortController,
  ) {
    dispatch({ type: "CHAT_SOURCE_SELECTED", id, source });
    try {
      await chat.startConversation(source, query, "agent", model, null, undefined, controller.signal, { taskId: id });
      startingChats.current.delete(id);
    } catch (error) {
      failChatStartup(id, controller, error);
    }
  }

  async function submitHomeChat(query: string, selectedSource: DataSource | null) {
    const id = crypto.randomUUID();
    const controller = new AbortController();
    const startup: ChatStartup = { controller };
    startingChats.current.set(id, startup);
    dispatch({ type: "CHAT_SUBMITTED", id, title: query, createdAt: Date.now() });

    let source: DataSource;
    try {
      const resolved = await bff.resolveDataSource(query, modelId, controller.signal);
      source = resolved.source;
    } catch {
      if (controller.signal.aborted) return;
      if (!selectedSource) {
        failChatStartup(id, controller, new Error(AUTO_MATCH_MANUAL_SELECT_HINT));
        return;
      }
      source = selectedSource;
    }
    if (controller.signal.aborted) return;
    if (selectedSource && selectedSource.id !== source.id) {
      startup.confirmSource = (choice) => {
        startup.confirmSource = undefined;
        void createSubmittedChat(id, query, choice, modelId, controller);
      };
      dispatch({
        type: "CHAT_SOURCE_MISMATCH",
        id,
        mismatch: { selectedSource, suggestedSource: source },
      });
      return;
    }
    await createSubmittedChat(id, query, source, modelId, controller);
  }

  function confirmSubmittedSource(source: DataSource) {
    if (activeConversation) startingChats.current.get(activeConversation.id)?.confirmSource?.(source);
  }

  function discardSubmittedChat(id: string) {
    startingChats.current.get(id)?.controller.abort();
    startingChats.current.delete(id);
    dispatch({ type: "CHAT_START_DISCARDED", id });
  }

  function stopConversation(id: string) {
    if (startingChats.current.has(id)) discardSubmittedChat(id);
    else chat.cancel(id);
  }

  const onDeleteConversation = (id: string) => {
    if (state.conversations.find((conversation) => conversation.id === id)?.provisional) discardSubmittedChat(id);
    else void chat.deleteConversation(id);
  };

  const openConversation = (id: string, view?: "result" | "canvas") => {
    const conversation = state.conversations.find((item) => item.id === id);
    if (!conversation) return;
    if (!conversation.temporary) discardTemporaryChat();
    setCanvasSourceMismatch(null);
    dispatch({ type: "OPEN_CONVERSATION", id, view });
  };

  // Toast (and optional desktop notification) when a chat you're not looking at finishes.
  useCompletionNotifications(
    state.conversations,
    (conversation) => {
      if (state.view === "result") return conversation.id === state.activeId;
      if (state.view === "canvas") {
        return (
          conversation.id === state.activeId ||
          conversationWorkId(state.conversations, conversation) === state.currentCanvasWorkId
        );
      }
      return false;
    },
    (conversation) => openConversation(conversation.id, conversation.mode === "workspace" ? "canvas" : "result"),
  );

  const clearCanvasTransitionTimer = () => {
    if (canvasTransitionTimeoutRef.current !== null) {
      window.clearTimeout(canvasTransitionTimeoutRef.current);
      canvasTransitionTimeoutRef.current = null;
    }
  };

  const showWorkspaceCanvas = (source: DataSource | null, preserveActiveThread = true) => {
    clearCanvasTransitionTimer();
    setCanvasTransitionPhase("enter");
    setWorkspaceSource(source);
    if (temporarySession) {
      dispatch({ type: "SET_VIEW", view: "canvas", canvasScope: "all" });
    } else {
      dispatch({
        type: "OPEN_WORKSPACE",
        database: source?.display_name ?? "Canvas",
        preserveActiveThread,
      });
    }
    canvasTransitionTimeoutRef.current = window.setTimeout(() => {
      setCanvasTransitionPhase(null);
      canvasTransitionTimeoutRef.current = null;
    }, CANVAS_TRANSITION_MS + 80);
  };

  const openWorkspace = (source: DataSource | null) => {
    setCanvasSourceMismatch(null);
    showWorkspaceCanvas(source);
  };

  const startOverWorkspace = (view: "home" | "canvas" = "home") => {
    setCanvasSourceMismatch(null);
    setWorkspaceResetToken((token) => token + 1);
    if (temporarySession) {
      discardTemporaryChat();
      setTemporarySession(createTemporarySession());
      dispatch({ type: "NEW_FLOW" });
      dispatch({ type: "SET_VIEW", view });
      return;
    }
    dispatch({ type: "START_OVER_WORKSPACE", view, canvasWorkId: createCanvasWorkId() });
  };

  const openWorkspaceSetup = () => {
    openSettings("connections");
  };

  const handleDataConnectionChanged = async (source?: DataSource) => {
    if (source?.ready) {
      setWorkspaceSource(source);
    } else if (!workspaceSource) {
      try {
        await refreshWorkspaceSources();
      } catch {
        // Home and the modal surface the backend error; this fallback is best effort.
      }
    }
    setDataConnectionVersion((version) => version + 1);
  };

  async function resolveWorkspaceSource(query: string): Promise<DataSource> {
    const signal = temporarySession?.controller.signal;
    const resolved = await bff.resolveDataSource(query, modelId, signal, temporaryChat);
    signal?.throwIfAborted();
    return resolved.source;
  }

  function startCanvasConversationWithSource(
    source: DataSource,
    query: string,
    branchTarget?: BranchTarget | null,
    parentContext?: string,
    canvasTone?: CanvasToneId,
  ) {
    setCanvasSourceMismatch(null);
    const canvasWorkId = temporarySession?.workId ?? canvasWorkIdForStart(state.conversations, state.currentCanvasWorkId, branchTarget);
    return chat.startConversation(
      source,
      query,
      "workspace",
      modelId,
      branchTarget ? { ...branchTarget, parentContext } : null,
      "all",
      temporarySession?.controller.signal,
      { canvasTone, canvasWorkId, temporary: temporaryChat },
    );
  }

  async function startPendingCanvasMismatch(source: DataSource) {
    if (!canvasSourceMismatch) return;
    setWorkspaceSource(source);
    await startCanvasConversationWithSource(
      source,
      canvasSourceMismatch.query,
      canvasSourceMismatch.branchTarget,
      canvasSourceMismatch.parentContext,
      canvasSourceMismatch.canvasTone,
    );
  }

  async function handleDisconnectWorkspaceDataGroup(groupId: string) {
    if (groupId !== "bird" && groupId !== "bird_interact_a") return;
    await bff.disconnectDemoGroup(groupId as DemoGroupId);
    await refreshWorkspaceSources();
    setDataConnectionVersion((version) => version + 1);
  }

  /** Put a demo source back to its original data. Rethrows so the sidebar keeps its confirm open. */
  async function resetDataSource(source: DataSource) {
    await resetSourceFlow(source, {
      reset: (id) => bff.resetDataSource(id),
      onReset: (writeIds) => dispatch({ type: "SOURCE_RESET", sourceId: source.id, writeIds }),
      // The version bump re-fetches the sources (and HomePage relies on it); it cannot be skipped by a failed fetch.
      refresh: async () => setDataConnectionVersion((version) => version + 1),
      success: (message) => toast.success(message),
      error: (message) => toast.error(message),
    });
  }

  /** Pre-select a source (null = Auto) for the next new chat on the home page. */
  function preselectSourceForNewChat(source: DataSource | null) {
    setWorkspaceSource(source);
    setCanvasSourceMismatch(null);
    setDataSelectionToken((token) => token + 1);
    setDataConnectionVersion((version) => version + 1);
  }

  /** From an open chat's Data tab: its source is fixed, so go home and start over with this one. */
  function startNewChatWithSource(source: DataSource | null) {
    preselectSourceForNewChat(source);
    newFlow();
  }

  /** One delete path for both pages; refreshing here keeps the home and chat lists in step. */
  async function deleteDataSource(source: DataSource) {
    const inUse = state.view === "result" && activeConversation?.source?.id === source.id;
    await confirmAndDeleteConnection(source, inUse, {
      confirm: (message) => window.confirm(message),
      remove: (connectionId) => bff.deleteDatabaseConnection(connectionId),
      // The version bump re-fetches the sources (and HomePage relies on it); it cannot be skipped by a failed fetch.
      refresh: async () => setDataConnectionVersion((version) => version + 1),
    });
  }

  async function deleteDataSourceFromChat(source: DataSource) {
    try {
      await deleteDataSource(source);
    } catch (error) {
      toast.error(`Failed to delete connection: ${error instanceof Error ? error.message : String(error)}`);
    }
  }

  async function disconnectDemoGroupFromChat(groupId: DemoGroupId) {
    if (!window.confirm(disconnectDemoGroupMessage(groupId))) return;
    try {
      await handleDisconnectWorkspaceDataGroup(groupId);
    } catch (error) {
      toast.error(`Failed to disconnect data source: ${error instanceof Error ? error.message : String(error)}`);
    }
  }

  let content: React.ReactNode;
  if (state.view === "result" && activeConversation) {
    content = (
      <AgentResultPage
        key={activeConversation.id}
        conversation={activeConversation}
        conversations={state.conversations}
        onShowProcess={() => dispatch({ type: "SET_VIEW", view: "canvas", canvasScope: "all" })}
        onNewFlow={newFlow}
        onOpen={openConversation}
        onDeleteConversation={onDeleteConversation}
        onAnswer={chat.answerPending}
        onAnswerWrite={chat.answerWrite}
        onAnswerRevert={chat.answerRevert}
        onRevertTurn={chat.revertTurn}
        onDismissRevert={(id) => dispatch({ type: "DISMISS_REVERT", id })}
        onFollowUp={(_database, query) =>
          Promise.resolve(
            chat.sendMessage(activeConversation.id, query, modelId, activeConversation.rawEvents.length - 1),
          )
        }
        onStop={stopConversation}
        onConfirmStartupSource={confirmSubmittedSource}
        onOpenLlmConfig={() => openSettings("models")}
        dataSources={connectedSidebarSources}
        onStartChatWithSource={startNewChatWithSource}
        onDeleteDataSource={(source) => void deleteDataSourceFromChat(source)}
        onDisconnectDemoGroup={(groupId) => void disconnectDemoGroupFromChat(groupId)}
        onResetSource={resetDataSource}
      />
    );
  } else if (state.view === "workspace_setup") {
    content = (
      <WorkspaceSetupPage
        conversations={state.conversations}
        onNewFlow={newFlow}
        onBack={() => dispatch({ type: "SET_VIEW", view: "home" })}
        onOpen={openConversation}
        onDeleteConversation={onDeleteConversation}
        onOpenLlmConfig={() => openSettings("models")}
      />
    );
  } else if (state.view === "canvas" && (temporarySession || state.canvasDb || activeConversation)) {
    content = (
      <CanvasPage
        conversations={state.conversations}
        key={temporarySession?.workId ?? state.currentCanvasWorkId}
        onSelectConversation={(id) => openConversation(id, "canvas")}
        canvasDb={activeConversation?.database || (temporarySession ? workspaceSource?.display_name : state.canvasDb) || "Canvas"}
        activeId={state.activeId}
        onDeleteConversation={onDeleteConversation}
        onShowChat={() => activeConversation
          ? dispatch({ type: "SET_VIEW", view: "result" })
          : dispatch({ type: "NEW_FLOW" })}
        temporaryChat={temporaryChat}
        onToggleTemporaryChat={temporaryChatEnabled ? () => {
          if (temporarySession) {
            newFlow();
          } else {
            setTemporarySession(createTemporarySession());
            setCanvasSourceMismatch(null);
            dispatch({ type: "NEW_FLOW" });
            dispatch({ type: "SET_VIEW", view: "canvas", canvasScope: "all" });
          }
        } : undefined}
        onStart={(database, query, branchTarget, canvasTone) => {
          const parentContext = buildBranchParentContext(state.conversations, branchTarget);
          const parentConversation = branchTarget
            ? state.conversations.find((conversation) => conversation.id === branchTarget.parentThreadId)
            : null;
          const lockedSource = parentConversation?.source ?? (temporarySession ? null : activeConversation?.source);
          if (lockedSource) return startCanvasConversationWithSource(lockedSource, query, branchTarget, parentContext, canvasTone);
          if (workspaceSource) {
            const signal = temporarySession?.controller.signal;
            return bff.resolveDataSource(query, modelId, signal, temporaryChat).then((resolved) => {
              signal?.throwIfAborted();
              if (resolved.source.id !== workspaceSource.id) {
                setCanvasSourceMismatch({
                  query,
                  branchTarget: branchTarget ?? null,
                  parentContext,
                  canvasTone,
                  selectedSource: workspaceSource,
                  suggestedSource: resolved.source,
                  reason: resolved.reason,
                });
                return;
              }
              return startCanvasConversationWithSource(workspaceSource, query, branchTarget, parentContext, canvasTone);
            });
          }
          if (!workspaceSources.some((item) => item.ready)) {
            return Promise.reject(new Error("Connect data before asking a question."));
          }
          return resolveWorkspaceSource(query).then((source) =>
            startCanvasConversationWithSource(source, query, branchTarget, parentContext, canvasTone),
          );
        }}
        onAnswer={chat.answerPending}
        onAnswerWrite={chat.answerWrite}
        onAnswerRevert={chat.answerRevert}
        onRevertTurn={chat.revertTurn}
        onDismissRevert={(id) => dispatch({ type: "DISMISS_REVERT", id })}
        onStop={stopConversation}
        onConfirmStartupSource={confirmSubmittedSource}
        onNewFlow={newFlow}
        onStartOverWorkspace={() => startOverWorkspace("canvas")}
        workspaceResetToken={workspaceResetToken}
        transitionPhase={canvasTransitionPhase}
        onConnectData={openWorkspaceSetup}
        onOpenLlmConfig={() => openSettings("models")}
        hasDataSource={Boolean(activeConversation?.source ?? workspaceSource) || connectedSidebarSources.some((source) => source.ready)}
        dataSources={connectedSidebarSources}
        selectedDataSourceId={workspaceSource?.id ?? null}
        onSelectDataSource={(source) => {
          setWorkspaceSource(source);
          setCanvasSourceMismatch(null);
        }}
        onSelectAutoDataSource={() => {
          setWorkspaceSource(null);
          setCanvasSourceMismatch(null);
        }}
        sourceMismatch={
          canvasSourceMismatch
            ? {
                selectedName: canvasSourceMismatch.selectedSource.display_name,
                suggestedName: canvasSourceMismatch.suggestedSource.display_name,
                reason: canvasSourceMismatch.reason,
              }
            : null
        }
        onUseSuggestedDataSource={() => void startPendingCanvasMismatch(canvasSourceMismatch!.suggestedSource)}
        onConfirmSelectedDataSource={() => void startPendingCanvasMismatch(canvasSourceMismatch!.selectedSource)}
        onDisconnectDataGroup={handleDisconnectWorkspaceDataGroup}
      />
    );
  } else {
    content = (
      <HomePage
        conversations={state.conversations}
        activeId={state.activeId}
        temporaryChat={temporaryChat}
        onToggleTemporaryChat={temporaryChatEnabled ? () => {
          if (temporarySession) discardTemporaryChat();
          else setTemporarySession(createTemporarySession());
        } : undefined}
        onNewFlow={newFlow}
        onOpen={openConversation}
        onDeleteConversation={onDeleteConversation}
        onSubmitChat={submitHomeChat}
        onStartTemporaryChat={startTemporaryHomeChat}
        selectedDataSource={workspaceSource}
        selectedSourceToken={dataSelectionToken}
        onOpenCanvas={openWorkspace}
        onDisconnectDemoGroup={handleDisconnectWorkspaceDataGroup}
        onResetSource={resetDataSource}
        onDeleteConnection={deleteDataSource}
        onOpenConnections={() => openSettings("connections")}
        onOpenLlmConfig={() => openSettings("models")}
        dataConnectionVersion={dataConnectionVersion}
      />
    );
  }

  return (
    <ModelContext.Provider value={{ models, selectedId: modelId, setSelectedId: setModelId }}>
      <SettingsContext.Provider value={openSettings}>
      <SidebarWidthContext.Provider value={{ width: state.sidebar_width, dispatch }}>
      {content}
      <SettingsModal
        open={settingsTab !== null}
        initialTab={settingsTab ?? undefined}
        addModel={settingsAddModel}
        connectionId={settingsConnectionId}
        onClose={() => setSettingsTab(null)}
        onModelsChanged={refreshModels}
        onDataSourcesChanged={handleDataConnectionChanged}
        onSelectDataSourceAndClose={(source) => {
          preselectSourceForNewChat(source);
          if (state.view !== "home" && !temporarySession) newFlow();
          setSettingsTab(null);
        }}
        onOpenDataSourceInCanvas={(source) => {
          setSettingsTab(null);
          setCanvasSourceMismatch(null);
          setDataSelectionToken((token) => token + 1);
          const sameSource = activeConversation?.source?.id === source.id;
          showWorkspaceCanvas(source, sameSource);
        }}
      />
      </SidebarWidthContext.Provider>
      </SettingsContext.Provider>
    </ModelContext.Provider>
  );
}
