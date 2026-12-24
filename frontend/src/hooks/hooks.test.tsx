import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetBriefing, useBriefing } from "./useBriefing";
import { useAccount } from "./useAccount";
import { useTaskRun } from "./useTaskRun";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

let handler: (url: string) => Response | Promise<Response>;
let calls: string[];

beforeEach(() => {
  calls = [];
  resetBriefing();
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string) => {
      calls.push(url);
      return Promise.resolve(handler(url));
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

describe("useTaskRun", () => {
  it("stops polling a run that's gone, and never returns another id's run", async () => {
    handler = (url) => (url.endsWith("/a") ? json(200, { id: "a", status: "running" }) : json(404, { detail: "No such run." }));
    const onFinished = vi.fn();
    const { result, rerender } = renderHook(({ id }) => useTaskRun(id, onFinished), {
      initialProps: { id: "a" as string | null },
    });
    await waitFor(() => expect(result.current?.id).toBe("a"));
    rerender({ id: "b" });
    expect(result.current).toBeNull(); // not a's run under b's id
    await waitFor(() => expect(onFinished).toHaveBeenCalledTimes(1)); // 404: permanent
    const asked = calls.filter((c) => c.endsWith("/b")).length;
    await new Promise((r) => setTimeout(r, 1200));
    expect(calls.filter((c) => c.endsWith("/b")).length).toBe(asked); // no more polls
    rerender({ id: null });
    expect(result.current).toBeNull();
  });
});

describe("useAccount", () => {
  it("tells a failure from no session, and keeps an account to its person", async () => {
    handler = () => json(500, { detail: "Something broke." });
    const { result, rerender } = renderHook(({ who }) => useAccount(true, who), { initialProps: { who: "jane" } });
    await waitFor(() => expect(result.current.status).toBe("failed"));
    expect(result.current.error).toMatch(/broke/);
    handler = () => json(401, { detail: "Sign in." });
    act(() => result.current.reload());
    await waitFor(() => expect(result.current.status).toBe("signed-out"));
    handler = () => json(200, { plan: { plan: "pro" }, tracked: 10 });
    act(() => result.current.reload());
    await waitFor(() => expect(result.current.account?.tracked).toBe(10));
    let land: (r: Response) => void = () => {};
    handler = () => new Promise<Response>((resolve) => (land = resolve)); // the next person's, still pending
    rerender({ who: "sam" });
    expect(result.current.account).toBeNull(); // not Jane's account
    expect(result.current.status).toBe("loading");
    land(json(200, { plan: { plan: "starter" }, tracked: 0 }));
    await waitFor(() => expect(result.current.status).toBe("ready"));
  });

  it("shares one request between hooks that mount together", async () => {
    handler = () => json(200, { plan: { plan: "pro" }, tracked: 3 });
    const first = renderHook(() => useAccount(true, "jane"));
    const second = renderHook(() => useAccount(true, "jane"));
    await waitFor(() => expect(first.result.current.account && second.result.current.account).toBeTruthy());
    expect(calls.filter((c) => c === "/api/account")).toHaveLength(1);
  });
});

describe("useBriefing", () => {
  it("doesn't keep a failed briefing: the next ask tries again", async () => {
    handler = () => json(500, { detail: "down" });
    const first = renderHook(() => useBriefing("jane@acme.example"));
    await waitFor(() => expect(first.result.current).toBeNull());
    first.unmount();
    handler = () => json(200, { ticker: [], stories: [], highlights: [] });
    const second = renderHook(() => useBriefing("jane@acme.example"));
    await waitFor(() => expect(second.result.current).toEqual({ ticker: [], stories: [], highlights: [] }));
    expect(calls.filter((c) => c.startsWith("/api/briefing"))).toHaveLength(2);
  });
});
