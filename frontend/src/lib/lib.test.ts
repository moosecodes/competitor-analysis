import { trackedCompany } from "./signals";
import { describe, expect, it } from "vitest";
import type { ProgressEvent } from "../api/types";
import { sampleReport } from "../test/fixture";
import { formatAge, formatDuration, formatRetry, formatUntil, initials, parseVersion, verificationSentence } from "./format";
import { initialProgress, progressReducer, type ProgressState, type StreamMessage } from "./progress";
import { isStaleBuildError, reloadOnce, reloadOnStaleBuild } from "./staleBuild";
import { averageScore, stackOffsets, strongestRival, type Dot } from "./scores";
import { ASK_BODY_BYTES, HISTORY_ANSWER_CHARS, historyFor } from "./ask";
import {
  codeProblem,
  emailProblem,
  MIN_PASSWORD,
  nameProblem,
  newPasswordProblem,
  passwordProblem,
  passwordRules,
  retypeProblem,
} from "./validation";

const ev = (step: ProgressEvent["step"], status: ProgressEvent["status"], message = "", data = {}): StreamMessage => ({
  type: "progress",
  event: { step, status, message, data },
});
const run = (messages: StreamMessage[]): ProgressState => messages.reduce(progressReducer, initialProgress());

describe("progressReducer", () => {
  it("shows a structured lookup as what the agent is doing, without counting it as a search", () => {
    const state = run([
      ev("research", "started", "2 researchers working in parallel", { agents: ["NVIDIA", "AMD"], total: 10, round: 1 }),
      ev("research", "progress", "NVIDIA pricing", { agent: "NVIDIA", completed: 1, total: 10, results: 5 }),
      ev("research", "progress", "SEC filings: NVIDIA", { agent: "NVIDIA", lookup: true, results: 2 }),
    ]);
    expect(state.agents[0]).toEqual({ name: "NVIDIA", status: "working", searches: 1, sources: 0, last: "SEC filings: NVIDIA" });
    expect(state.research.completed).toBe(1);
  });

  it("follows each researcher agent (pipeline v2)", () => {
    const state = run([
      ev("research", "started", "3 researchers working in parallel", { agents: ["NVIDIA", "AMD", "Intel"], total: 14, round: 1 }),
      ev("research", "progress", "AMD MI300 market share", { agent: "AMD", completed: 1, total: 14, results: 5 }),
      ev("research", "progress", "NVIDIA Blackwell pricing", { agent: "NVIDIA", completed: 2, total: 14, results: 5 }),
      ev("research", "progress", "AMD ROCm adoption", { agent: "AMD", completed: 3, total: 14, results: 4 }),
      ev("research", "progress", "AMD: done · 2 searches, 9 pages", { agent: "AMD", finished: true, searches: 2, sources: 9, failed: false }),
      ev("research", "progress", "Intel: stopped early · 0 searches, 0 pages", { agent: "Intel", finished: true, searches: 0, sources: 0, failed: true }),
    ]);
    expect(state.agents).toEqual([
      { name: "NVIDIA", status: "working", searches: 1, sources: 0, last: "NVIDIA Blackwell pricing" },
      { name: "AMD", status: "done", searches: 2, sources: 9, last: "AMD ROCm adoption" },
      { name: "Intel", status: "stopped", searches: 0, sources: 0, last: "" },
    ]);
    expect(state.research).toMatchObject({ completed: 3, total: 14 });
    expect(state.activity).toEqual(["AMD MI300 market share", "NVIDIA Blackwell pricing", "AMD ROCm adoption"]);
  });

  it("counts the searches a researcher starts with from earlier research, without counting them as run now", () => {
    const state = run([
      ev("research", "started", "2 researchers working in parallel", { agents: ["AMD", "NVIDIA"], total: 2, round: 1 }),
      ev("research", "progress", "AMD: starting from earlier research (4 searches, 18 pages)", { agent: "AMD", reused: 4 }),
      ev("research", "progress", "NVIDIA: starting from earlier research (6 searches, 25 pages)", { agent: "NVIDIA", reused: 6 }),
      ev("research", "progress", "NVIDIA: done · 6 searches, 25 pages", { agent: "NVIDIA", finished: true, searches: 6, sources: 25, failed: false, reused: 6 }),
      ev("research", "progress", "AMD roadmap 2027", { agent: "AMD", completed: 1, total: 2, results: 5 }),
    ]);
    expect(state.agents).toEqual([
      { name: "AMD", status: "working", searches: 5, sources: 0, reused: 4, last: "AMD roadmap 2027" },
      { name: "NVIDIA", status: "done", searches: 6, sources: 25, reused: 6, last: "NVIDIA: starting from earlier research (6 searches, 25 pages)" },
    ]);
    expect(state.research).toMatchObject({ completed: 1, total: 2 });
  });

  it("follows the fact-check step", () => {
    const state = run([
      ev("draft", "completed", "Report drafted"),
      ev("verify", "started", "Fact-checking 41 claims against their sources", { total: 41 }),
      ev("verify", "progress", "Checked 12 of 41 claims", { checked: 12, total: 41 }),
    ]);
    expect(state.steps.verify).toEqual({ status: "active", detail: "Checked 12 of 41 claims" });
    const done = progressReducer(state, ev("verify", "completed", "38 of 41 claims backed as written, 2 corrected, 1 removed"));
    expect(done.steps.verify).toEqual({ status: "done", detail: "38 of 41 claims backed as written, 2 corrected, 1 removed" });
  });

  it("walks the steps and records plan details", () => {
    const state = run([
      ev("plan", "started", "Identifying"),
      ev("plan", "completed", "NVIDIA · Semis", { company: "NVIDIA", sector: "Semis", competitors: ["AMD", "Intel"] }),
      ev("research", "started", "Searching", { round: 1, total: 3 }),
      ev("research", "progress", "q1", { completed: 1, total: 3 }),
      ev("research", "progress", "q2", { completed: 2, total: 3 }),
    ]);
    expect(state.steps.plan.status).toBe("done");
    expect(state.steps.research.status).toBe("active");
    expect(state.company).toBe("NVIDIA");
    expect(state.competitors).toEqual(["AMD", "Intel"]);
    expect(state.research).toMatchObject({ completed: 2, total: 3, round: 1 });
    expect(state.activity).toEqual(["q1", "q2"]);
  });

  it("handles a second research round after review", () => {
    const state = run([
      ev("research", "started", "", { round: 1, total: 2 }),
      ev("research", "completed", "", { sources: 8 }),
      ev("review", "started"),
      ev("review", "completed", "Filling 1 gaps"),
      ev("research", "started", "", { round: 2, total: 1 }),
    ]);
    expect(state.steps.review.status).toBe("done");
    expect(state.steps.research.status).toBe("active");
    expect(state.research).toMatchObject({ round: 2, total: 1, completed: 0, sources: 8 });
  });

  it("marks review skipped when drafting starts without it", () => {
    const state = run([ev("research", "completed"), ev("draft", "started", "Selecting")]);
    expect(state.steps.review.status).toBe("skipped");
    expect(state.steps.draft.status).toBe("active");
  });

  it("caps the activity log", () => {
    const state = run(Array.from({ length: 10 }, (_, i) => ev("research", "progress", `q${i}`, { completed: i })));
    expect(state.activity).toHaveLength(6);
    expect(state.activity.at(-1)).toBe("q9");
  });

  it("records outcomes", () => {
    expect(progressReducer(initialProgress(), { type: "done", slug: "nvidia" }).outcome).toEqual({ kind: "done", slug: "nvidia" });
    const failed = progressReducer(initialProgress(), { type: "failed", error: { kind: "invalid_company", message: "No" } });
    expect(failed.outcome).toMatchObject({ kind: "failed" });
  });
});

describe("scores", () => {
  const dot = (company: string, score: number, role: Dot["role"]): Dot => ({ company, score, role, rationale: "" });

  it("keeps the most important dot on the centre line and stacks ties away from labels", () => {
    // Target ties: its label is above, so the others stack downward.
    const withTarget = stackOffsets([dot("A", 7, "other"), dot("T", 7, "target"), dot("R", 7, "rival")]);
    expect([withTarget.get("T"), withTarget.get("R"), withTarget.get("A")]).toEqual([0, 8, 16]);
    // Rival ties without the target: its label is below, so the others stack upward.
    const withRival = stackOffsets([dot("A", 6, "other"), dot("R", 6, "rival"), dot("B", 6, "other")]);
    expect([withRival.get("R"), withRival.get("A"), withRival.get("B")]).toEqual([0, -8, -16]);
    // Alone at its score: no offset.
    expect(stackOffsets([dot("C", 3, "other")]).get("C")).toBe(0);
  });

  it("picks the strongest rival by average score", () => {
    expect(strongestRival(sampleReport.companies)).toBe("Contoso Automation");
    expect(averageScore(sampleReport.companies[0]!)).toBeCloseTo(7, 5);
  });
});

describe("format", () => {
  const now = new Date("2026-11-27T12:00:00Z");
  it("formats ages, durations and retry hints", () => {
    expect(formatAge("2026-11-27T11:30:00Z", now)).toBe("just now");
    expect(formatAge("2026-11-27T07:00:00Z", now)).toBe("5h ago");
    expect(formatAge("2026-11-26T06:00:00Z", now)).toBe("yesterday");
    expect(formatDuration(58.4)).toBe("58s");
    expect(formatDuration(125)).toBe("2m 5s");
    expect(formatRetry(90)).toBe("2 minutes");
    expect(formatRetry(3600)).toBe("1 hour");
  });
  it("formats time left before expiry", () => {
    expect(formatUntil("2026-12-04T12:00:00Z", now)).toBe("in 7 days");
    expect(formatUntil("2026-11-28T12:00:00Z", now)).toBe("in 1 day");
    expect(formatUntil("2026-11-27T17:00:00Z", now)).toBe("in 5h");
    expect(formatUntil("2026-11-27T12:20:00Z", now)).toBe("in 20 min");
    expect(formatUntil("2026-11-27T11:00:00Z", now)).toBe("expired");
  });
  it("splits a release name into version and commit", () => {
    expect(parseVersion("v0.1.1-c88f300")).toEqual({ short: "v0.1.1", commit: "c88f300" });
    expect(parseVersion("c88f300-c88f300")).toEqual({ short: "c88f300", commit: "c88f300" }); // untagged deploy
    expect(parseVersion("dev")).toEqual({ short: "dev", commit: null });
  });
  it("builds initials", () => {
    expect(initials("Northwind Robotics")).toBe("NR");
    expect(initials("AT&T")).toBe("AT");
    expect(initials("NVIDIA")).toBe("N");
  });
});

describe("validation (mirrors backend/app/accounts.py and passwords.py)", () => {
  it("checks names", () => {
    expect(nameProblem("  ")).toBe("Enter your name.");
    expect(nameProblem("Sam Lee")).toBeNull();
    expect(nameProblem("x".repeat(81))).toMatch(/at most 80/);
  });

  it("checks email addresses", () => {
    expect(emailProblem("")).toBe("Enter your email address.");
    for (const bad of ["jane", "jane@", "jane@acme", "jane doe@acme.example", "<jane>@acme.example", "jane@-acme.example"]) {
      expect(emailProblem(bad)).toMatch(/like jane@example.com/);
    }
    for (const good of ["jane@acme.example", " Jane.Doe+x@Mail.Acme.co.uk ", "j@a-b.io"]) {
      expect(emailProblem(good)).toBeNull();
    }
  });

  it("checks passwords", () => {
    expect(passwordProblem("")).toBe("Enter your password.");
    expect(passwordProblem("x")).toBeNull(); // signing in: whatever the account has
    expect(newPasswordProblem("", "jane@acme.example")).toBe("Enter a password.");
    expect(newPasswordProblem("abcdefg", "jane@acme.example")).toBe(`Use at least ${MIN_PASSWORD} characters.`);
    expect(MIN_PASSWORD).toBe(8);
    expect(newPasswordProblem("abcdefgh", "jane@acme.example")).toBe("Include at least 1 special character, like ! # or ?.");
    expect(newPasswordProblem("abcdefg!", "jane@acme.example")).toBeNull();
    expect(newPasswordProblem("tangerine submarine 42", "jane@acme.example")).toMatch(/special character/); // spaces don't count
    expect(newPasswordProblem("pässwort ünd straße", "jane@acme.example")).toMatch(/special character/); // nor accented letters
    expect(newPasswordProblem("no_spaces_here", "jane@acme.example")).toBeNull();
    expect(newPasswordProblem("x".repeat(129), "jane@acme.example")).toMatch(/at most 128/);
    expect(newPasswordProblem("        ", "jane@acme.example")).toMatch(/only spaces/);
    expect(newPasswordProblem("Jane@Acme.example", "jane@acme.example")).toMatch(/email address/);
    expect(newPasswordProblem("janejane", "janejane@acme.example")).toMatch(/email address/);
    expect(newPasswordProblem("abababab", "jane@acme.example")).toMatch(/too easy/);
  });

  it("checks codes", () => {
    expect(codeProblem("")).toMatch(/Enter the 6-digit code/);
    expect(codeProblem("12345")).toBe("The code is 6 digits.");
    expect(codeProblem("123 456")).toBeNull();
  });
});

describe("password checklist", () => {
  const met = (password: string, email = "jane@acme.example") => passwordRules(password, email).map((r) => r.met);

  it("ticks nothing before anything is typed", () => {
    expect(met("")).toEqual([false, false, false, false]);
  });

  it("agrees with newPasswordProblem: every rule met exactly when the password is allowed", () => {
    for (const password of ["abcdefgh", "abababab", "        ", "jane", "Jane@Acme.example", "short", "tangerine submarine 42", "aab", "abcdefg!", "tangerine-submarine", "!!!!!!!!", "ab!ab!ab"]) {
      expect(met(password).every(Boolean), password).toBe(newPasswordProblem(password, "jane@acme.example") === null);
    }
  });

  it("checks the retyped password", () => {
    expect(retypeProblem("abcdefgh", "")).toBe("Type the password again.");
    expect(retypeProblem("abcdefgh", "abcdefgH")).toBe("The passwords don't match.");
    expect(retypeProblem("abcdefgh", "abcdefgh")).toBeNull();
  });
});

describe("verificationSentence (the same as the PDF's)", () => {
  const say = (v: Partial<{ checked: number; supported: number; corrected: number; removed: number }>) =>
    verificationSentence({ checked: 40, supported: 40, corrected: 0, removed: 0, ...v });

  it("says how many claims were backed, corrected and removed", () => {
    expect(say({})).toBe("Fact-checked: 40 of 40 cited claims were backed by their sources as written.");
    expect(say({ supported: 37, corrected: 2, removed: 1 })).toBe(
      "Fact-checked: 37 of 40 cited claims were backed by their sources as written; 2 were corrected and 1 removed.",
    );
    expect(say({ supported: 39, corrected: 1 })).toBe(
      "Fact-checked: 39 of 40 cited claims were backed by their sources as written; 1 was corrected.",
    );
    expect(say({ supported: 38, removed: 2 })).toBe(
      "Fact-checked: 38 of 40 cited claims were backed by their sources as written; 2 were removed.",
    );
    expect(say({ checked: 0, supported: 0 })).toBeNull();
  });

  it("says what else was checked, word for word as the backend does", () => {
    expect(
      verificationSentence({
        checked: 40, supported: 38, corrected: 1, removed: 1, unchecked: 2, double_checked: 39,
        prose_checked: 8, prose_rewritten: 2, prose_unchecked: 1,
      }),
    ).toBe(
      "Fact-checked: 38 of 40 cited claims were backed by their sources as written; 1 was corrected and 1 removed." +
        " Those it passed were checked again by a second, stronger model." +
        " 2 claims couldn't be checked and were kept unverified." +
        " The headline, summary and other uncited text were checked against the claims; 2 parts rewritten." +
        " 1 uncited part couldn't be checked.",
    );
  });
});

describe("reloadOnStaleBuild", () => {
  const stale = new TypeError("Failed to fetch dynamically imported module: https://x.example/assets/ReportPage-old.js");

  it("recognises a missing page file in each browser's wording", () => {
    expect(isStaleBuildError(stale)).toBe(true);
    expect(isStaleBuildError(new TypeError("Importing a module script failed."))).toBe(true);
    expect(isStaleBuildError(new TypeError("error loading dynamically imported module"))).toBe(true);
    expect(isStaleBuildError(new Error("Network down"))).toBe(false);
  });

  it("reloads on a stale page file, and passes other errors on", async () => {
    let reloads = 0;
    const reload = () => {
      reloads += 1;
      return true;
    };
    void reloadOnStaleBuild(() => Promise.reject(stale), reload)();
    await Promise.resolve();
    await Promise.resolve();
    expect(reloads).toBe(1);
    await expect(reloadOnStaleBuild(() => Promise.reject(new Error("boom")), reload)()).rejects.toThrow("boom");
    await expect(reloadOnStaleBuild(() => Promise.resolve(42), reload)()).resolves.toBe(42);
  });

  it("reloads at most once a minute, so an outage shows its error", () => {
    sessionStorage.clear();
    let reloads = 0;
    const reload = () => {
      reloads += 1;
    };
    expect(reloadOnce(1_000_000, reload)).toBe(true);
    expect(reloadOnce(1_030_000, reload)).toBe(false);
    expect(reloadOnce(1_070_000, reload)).toBe(true);
    expect(reloads).toBe(2);
  });

  it("shows the error when a reload already happened", async () => {
    await expect(reloadOnStaleBuild(() => Promise.reject(stale), () => false)()).rejects.toBe(stale);
  });
});

describe("trackedCompany", () => {
  it("keeps server keys for namesakes and Unicode names", () => {
    const list = [
      { key: "acme", name: "Acme", website: "one.example" },
      { key: "acme-2", name: "Acme", website: "two.example" },
      { key: "server-id", name: "東京", website: null },
    ];
    expect(trackedCompany(list, "Acme", "two.example")?.key).toBe("acme-2");
    expect(trackedCompany(list, "Acme", "third.example")).toBeUndefined();
    expect(trackedCompany(list, "東京")?.key).toBe("server-id");
    expect(trackedCompany(list, "上海")).toBeUndefined();
  });
});

describe("historyFor (Ask's context)", () => {
  it("cuts long answers and drops the oldest turns until the request fits the proxy", () => {
    const long = "word ".repeat(2000);
    const turn = { question: "q".repeat(500), answer: long };
    const sent = historyFor("Next question?", [turn, turn, turn, turn, turn]);
    expect(sent.length).toBeLessThanOrEqual(4);
    expect(sent.every((t) => t.answer.length <= HISTORY_ANSWER_CHARS)).toBe(true);
    const size = new TextEncoder().encode(JSON.stringify({ question: "Next question?", history: sent })).length;
    expect(size).toBeLessThanOrEqual(ASK_BODY_BYTES);
    // multibyte text reaches the byte limit sooner: fewer turns are kept, none over it
    const wide = { question: "q", answer: "日本語 ".repeat(600) };
    const kept = historyFor("Next?", [wide, wide, wide, wide]);
    expect(new TextEncoder().encode(JSON.stringify({ question: "Next?", history: kept })).length).toBeLessThanOrEqual(ASK_BODY_BYTES);
    expect(kept.length).toBeLessThan(4);
  });
});
