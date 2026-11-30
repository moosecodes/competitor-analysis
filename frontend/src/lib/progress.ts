import type { FailedEvent, ProgressEvent, Step } from "../api/types";

export type StepStatus = "pending" | "active" | "done" | "skipped";

export interface ProgressState {
  steps: Record<Step, { status: StepStatus; detail: string }>;
  company: string | null;
  sector: string | null;
  competitors: string[];
  research: { completed: number; total: number; sources: number; round: number };
  activity: string[]; // newest last, capped
  outcome: { kind: "done"; slug: string } | { kind: "failed"; error: FailedEvent } | null;
}

export type StreamMessage =
  | { type: "progress"; event: ProgressEvent }
  | { type: "done"; slug: string }
  | { type: "failed"; error: FailedEvent };

export const STEPS: { id: Step; label: string; description: string }[] = [
  { id: "plan", label: "Plan", description: "Identify the company, its sector and rivals" },
  { id: "research", label: "Research", description: "Search the web for current evidence" },
  { id: "review", label: "Review", description: "Find gaps and research them" },
  { id: "draft", label: "Draft", description: "Pick the best evidence and write the report" },
  { id: "verify", label: "Fact-check", description: "Check every cited claim against its source" },
];

const ACTIVITY_LIMIT = 6;

export function initialProgress(): ProgressState {
  return {
    steps: {
      plan: { status: "pending", detail: "" },
      research: { status: "pending", detail: "" },
      review: { status: "pending", detail: "" },
      draft: { status: "pending", detail: "" },
      verify: { status: "pending", detail: "" },
    },
    company: null,
    sector: null,
    competitors: [],
    research: { completed: 0, total: 0, sources: 0, round: 0 },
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
    if (step === "research") {
      next.research = { ...state.research, completed: 0, total: num(data.total), round: num(data.round, 1) };
    }
  } else if (status === "progress") {
    if (steps[step].status === "pending") set(step, "active");
    if (step === "research") {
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
