import type { FailedEvent, ProgressEvent, Step } from "../api/types";

export type StepStatus = "pending" | "active" | "done" | "skipped";

export interface ProgressState {
  steps: Record<Step, { status: StepStatus; detail: string }>;
  company: string | null;
  sector: string | null;
  competitors: string[];
  research: { completed: number; total: number; sources: number; round: number };
  /** One researcher agent per company, in the order the run named them (pipeline v2; empty for v1). */
  agents: Agent[];
  activity: string[]; // newest last, capped
  outcome: { kind: "done"; slug: string } | { kind: "failed"; error: FailedEvent } | null;
}

export interface Agent {
  name: string;
  status: "working" | "done" | "stopped";
  searches: number;
  sources: number;
  last: string; // what it searched for most recently
  /** Searches it started with, from earlier research on its company (backend/app/pipeline/evidence.py). */
  reused?: number;
}

export type StreamMessage =
  | { type: "progress"; event: ProgressEvent }
  | { type: "done"; slug: string }
  | { type: "failed"; error: FailedEvent };

export interface StepInfo {
  id: Step;
  label: string;
  description: string;
}

/** The steps a report goes through (backend/app/pipeline/graph.py), as the home page, the
 * landing page and a running report's progress describe them. */
export const STEPS: StepInfo[] = [
  {
    id: "plan",
    label: "Plan",
    description: "A planner agent confirms the company from its website and picks the rivals, or uses the ones you chose",
  },
  {
    id: "research",
    label: "Research",
    description: "One researcher agent per company, all at once, each choosing its own web searches",
  },
  {
    id: "draft",
    label: "Draft",
    description: "Every company is scored on six dimensions from its own evidence, the same in every report; then a writer agent writes the report, citing each claim",
  },
  {
    id: "verify",
    label: "Fact-Check",
    description: "A checker agent tests every cited claim against its source; unbacked claims are fixed once or cut",
  },
];

/** The older pipeline's separate gap review (PIPELINE=v1), shown only when a run has one. */
export const REVIEW_STEP: StepInfo = { id: "review", label: "Review", description: "Find gaps and research them" };

/** Scoring (backend/app/pipeline/scoring.py), between research and the draft: shown on a running
 * report's progress; the landing page folds it into Draft. */
export const SCORE_STEP: StepInfo = {
  id: "score",
  label: "Score",
  description: "Each company scored on its own evidence on a fixed scale, then all compared side by side",
};

const ACTIVITY_LIMIT = 6;

export function initialProgress(): ProgressState {
  return {
    steps: {
      plan: { status: "pending", detail: "" },
      research: { status: "pending", detail: "" },
      review: { status: "pending", detail: "" },
      score: { status: "pending", detail: "" },
      draft: { status: "pending", detail: "" },
      verify: { status: "pending", detail: "" },
    },
    company: null,
    sector: null,
    competitors: [],
    research: { completed: 0, total: 0, sources: 0, round: 0 },
    agents: [],
    activity: [],
    outcome: null,
  };
}

const num = (value: unknown, fallback = 0) => (typeof value === "number" ? value : fallback);
const strings = (value: unknown) => (Array.isArray(value) ? value.filter((v) => typeof v === "string") : []);

export function progressReducer(state: ProgressState, message: StreamMessage): ProgressState {
  if (message.type === "done") return { ...state, outcome: { kind: "done", slug: message.slug } };
  if (message.type === "failed") return { ...state, outcome: { kind: "failed", error: message.error } };

  const { step, status, message: text, data } = message.event;
  const steps = { ...state.steps };
  const next: ProgressState = { ...state, steps };
  const set = (id: Step, stepStatus: StepStatus, detail = steps[id].detail) => {
    steps[id] = { status: stepStatus, detail };
  };

  if (status === "started") {
    set(step, "active", text);
    // The pipeline skips review when the round budget is spent.
    if (step === "draft" && steps.review.status === "pending") set("review", "skipped", "Not needed");
    if (step === "draft" && steps.score.status === "pending") set("score", "skipped", "Scored by the writer"); // an older pipeline
    if (step === "research") {
      next.research = { ...state.research, completed: 0, total: num(data.total), round: num(data.round, 1) };
      next.agents = strings(data.agents).map((name) => ({ name, status: "working", searches: 0, sources: 0, last: "" }));
    }
  } else if (status === "progress") {
    if (steps[step].status === "pending") set(step, "active");
    if (step === "research" && typeof data.agent === "string") {
      next.agents = state.agents.map((a) => (a.name === data.agent ? agentUpdate(a, text, data) : a));
      if (!data.finished) {
        next.research = { ...state.research, completed: num(data.completed, state.research.completed) };
        next.activity = [...state.activity, text].slice(-ACTIVITY_LIMIT);
      }
    } else if (step === "research") {
      next.research = { ...state.research, completed: num(data.completed), total: num(data.total, state.research.total) };
      next.activity = [...state.activity, text].slice(-ACTIVITY_LIMIT);
    } else {
      set(step, "active", text);
    }
  } else {
    set(step, "done", text);
    if (step === "plan") {
      next.sector = typeof data.sector === "string" ? data.sector : null;
      next.competitors = strings(data.competitors);
      next.company = typeof data.company === "string" ? data.company : null;
    }
    if (step === "research") next.research = { ...next.research, sources: num(data.sources) };
  }
  return next;
}

/** A researcher's row after one of its events: a search or lookup it ran, or that it finished. */
function agentUpdate(agent: Agent, text: string, data: Record<string, unknown>): Agent {
  if (data.finished) {
    return { ...agent, status: data.failed ? "stopped" : "done", searches: num(data.searches, agent.searches), sources: num(data.sources, agent.sources) };
  }
  // It starts from earlier research: those searches count, but weren't run now.
  if (data.reused) return { ...agent, reused: num(data.reused), searches: num(data.reused), last: text };
  // A structured lookup (SEC filings, job postings ...) isn't a web search: shown, not counted.
  if (data.lookup) return { ...agent, last: text };
  return { ...agent, searches: agent.searches + 1, last: text };
}
