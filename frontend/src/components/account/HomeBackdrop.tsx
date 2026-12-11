import type { DataSource, TaskItem } from "../../api/bff";
import { ChatHeader } from "../ChatHeader";
import { DataSourcePill } from "../home/DataSourcePill";
import { HomeComposer } from "../home/HomeComposer";
import { HomeHero } from "../home/HomeHero";
import { HomeSidebar } from "../home/HomeSidebar";
import { QuestionCards } from "../home/QuestionCards";

const nothing = () => {};

const demo = (id: string, name: string, question: string): { source: DataSource; task: TaskItem } => ({
  source: {
    id, source_group: "bird", engine: "sqlite", display_name: name, ready: true, source_type: "demo",
    database: id, db_path: null, schema_path: null, connection_id: null, description: "", reason: "",
  },
  task: {
    instance_id: id, source_id: id, database: id, amb_user_query: question,
    num_critical_ambiguity: 0, num_knowledge_ambiguity: 0, has_follow_up: false,
  },
});

const DEMOS = [
  demo("california_schools", "California Schools", "Please list the zip code of all the charter schools in Fresno County Office of Education."),
  demo("financial", "Financial", "Which transaction types have the highest average transaction amount?"),
  demo("formula_1", "Formula 1", "Which drivers have the most race wins?"),
];
const SOURCES = DEMOS.map((item) => item.source);
const TASKS = DEMOS.map((item) => item.task);

/** HomePage as a picture, for behind the login card: the same parts in the same places, with the
 *  demo data written in, because nobody is signed in to load any. Keep its layout in step with HomePage. */
export function HomeBackdrop() {
  return (
    <div inert className="app-shell-bg flex h-full w-full overflow-hidden text-ink">
      <HomeSidebar
        conversations={[]}
        activeSection="chat"
        onNewFlow={nothing}
        onOpen={nothing}
        dataSources={SOURCES}
      />
      <div className="flex min-w-0 flex-1 flex-col">
        <ChatHeader alignToComposer onModeChange={nothing} />
        <div className="min-h-0 flex-1 overflow-hidden px-6 pb-6 sm:px-8 lg:px-12">
          <div className="mx-auto flex w-full max-w-4xl flex-col pt-3 sm:pt-5">
            <div className="mb-6">
              <HomeHero />
            </div>
            <HomeComposer
              value=""
              onChange={nothing}
              onSend={nothing}
              onStop={nothing}
              mode="agent"
              busy={false}
              hint={null}
              onOpenLlmConfig={nothing}
              footerStart={<DataSourcePill source={null} />}
            />
            <div className="mt-6">
              <QuestionCards tasks={TASKS} sources={SOURCES} onPick={nothing} />
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
