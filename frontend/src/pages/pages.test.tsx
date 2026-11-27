import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetMetaCache } from "../hooks/useMeta";
import { routes } from "../routes";
import { sampleList, sampleReport } from "../test/fixture";

// ------------------------------------------------------------ fakes
type Handler = (url: string, init?: RequestInit) => Response | Promise<Response>;
let handler: Handler;
const jsonResponse = (status: number, body: unknown, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...headers } });

class FakeEventSource {
  static instances: FakeEventSource[] = [];
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 2;
  readyState = 0;
  closed = false;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  private listeners = new Map<string, ((e: MessageEvent) => void)[]>();
  constructor(public url: string) {
    FakeEventSource.instances.push(this);
  }
  addEventListener(type: string, fn: (e: MessageEvent) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), fn]);
  }
  emit(type: string, data: unknown) {
    act(() => this.listeners.get(type)?.forEach((fn) => fn(new MessageEvent(type, { data: JSON.stringify(data) }))));
  }
  close() {
    this.closed = true;
    this.readyState = 2;
  }
}

beforeEach(() => {
  resetMetaCache();
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => Promise.resolve(handler(url, init))));
  handler = (url) => (url === "/api/reports" ? jsonResponse(200, sampleList) : jsonResponse(404, { detail: "Not found." }));
});
afterEach(() => vi.unstubAllGlobals());

// Resolves once AccessGate has asked /api/access and rendered the app or the lock screen.
const renderAt = async (path: string) => {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const { container } = render(<RouterProvider router={router} />);
  await waitFor(() => expect(container).not.toBeEmptyDOMElement());
  return router;
};

// ------------------------------------------------------------ tests
describe("Header", () => {
  it("shows the release and model from /api/meta", async () => {
    handler = (url) =>
      url === "/api/meta" ? jsonResponse(200, { version: "v0.1.1-c88f300", model: "gpt-6-luna" }) : jsonResponse(200, sampleList);
    await renderAt("/");
    const chip = await screen.findByLabelText("Release v0.1.1, commit c88f300. Reports written by gpt-6-luna");
    expect(chip).toHaveTextContent("v0.1.1");
    expect(chip).toHaveTextContent("gpt-6-luna");
  });

  it("hides the chip when /api/meta is unavailable", async () => {
    await renderAt("/");
    await screen.findByRole("link", { name: /^Northwind Robotics/ });
    expect(screen.queryByLabelText(/^Release /)).not.toBeInTheDocument();
  });
});

describe("Reports menu", () => {
  it("lists cached reports with age and expiry, and opens one", async () => {
    const router = await renderAt("/");
    await userEvent.click(screen.getByRole("button", { name: "Reports" }));
    const panel = await screen.findByRole("dialog", { name: "Cached reports" });
    await within(panel).findByRole("link", { name: /^Northwind Robotics/ });

    const featured = within(panel).getByRole("region", { name: "Featured" });
    expect(featured).toHaveTextContent("Never expires");
    const recent = within(panel).getByRole("region", { name: "Recent" });
    expect(recent).toHaveTextContent(/Contoso Automation.*gpt-4o-mini.*Generated .*Expires/);
    expect(panel).toHaveTextContent("Cached reports2");

    handler = (url) => (url.includes("northwind") ? jsonResponse(200, sampleReport) : jsonResponse(200, sampleList));
    await userEvent.click(within(panel).getByRole("link", { name: /^Northwind Robotics/ }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/r/northwind-robotics"));
    expect(screen.queryByRole("dialog", { name: "Cached reports" })).not.toBeInTheDocument(); // closed on navigation
  });

  it("closes on Escape and returns focus to the button", async () => {
    await renderAt("/");
    const button = screen.getByRole("button", { name: "Reports" });
    await userEvent.click(button);
    expect(await screen.findByRole("dialog", { name: "Cached reports" })).toBeInTheDocument();
    expect(button).toHaveAttribute("aria-expanded", "true");
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(button).toHaveFocus();
  });

  it("says so when nothing is cached", async () => {
    handler = () => jsonResponse(200, { featured: [], recent: [] });
    await renderAt("/");
    await userEvent.click(screen.getByRole("button", { name: "Reports" }));
    expect(await screen.findByText(/No reports yet/)).toBeInTheDocument();
  });
});

describe("HomePage", () => {
  it("lists featured reports", async () => {
    await renderAt("/");
    expect(await screen.findByRole("link", { name: /^Northwind Robotics/ })).toHaveAttribute("href", "/r/northwind-robotics");
  });

  it("goes straight to a cached report", async () => {
    handler = (_url, init) =>
      init?.method === "POST" ? jsonResponse(200, { status: "ready", slug: "northwind-robotics" }) : jsonResponse(200, sampleList);
    const router = await renderAt("/");
    await userEvent.type(screen.getByLabelText("Company name"), "Northwind{enter}");
    await waitFor(() => expect(router.state.location.pathname).toBe("/r/northwind-robotics"));
  });

  it("follows a queued job", async () => {
    handler = (_url, init) =>
      init?.method === "POST" ? jsonResponse(202, { status: "queued", job_id: "j1" }) : jsonResponse(200, sampleList);
    const router = await renderAt("/");
    await userEvent.type(screen.getByLabelText("Company name"), "Acme{enter}");
    await waitFor(() => expect(router.state.location.pathname).toBe("/jobs/j1"));
  });

  it("explains rate limits with the retry time", async () => {
    handler = (_url, init) =>
      init?.method === "POST"
        ? jsonResponse(429, { detail: "You can generate 3 new reports per hour." }, { "Retry-After": "600" })
        : jsonResponse(200, sampleList);
    await renderAt("/");
    await userEvent.type(screen.getByLabelText("Company name"), "Acme{enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("3 new reports per hour. Try again in about 10 minutes.");
  });
});

describe("JobPage", () => {
  it("shows live progress and opens the report when done", async () => {
    const router = await renderAt("/jobs/j1");
    const source = FakeEventSource.instances[0]!;
    expect(source.url).toBe("/api/jobs/j1/events");

    source.emit("progress", { step: "plan", status: "completed", message: "Acme · Robots", data: { company: "Acme", sector: "Robots", competitors: ["Contoso"] } });
    source.emit("progress", { step: "research", status: "started", message: "Searching", data: { round: 1, total: 4 } });
    source.emit("progress", { step: "research", status: "progress", message: "Acme pricing", data: { completed: 1, total: 4 } });

    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Researching Acme");
    expect(screen.getByText(/Robots · against Contoso/)).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Searches completed" })).toHaveAttribute("aria-valuenow", "1");
    expect(screen.getByText("Acme pricing")).toBeInTheDocument();

    handler = (url) => (url.includes("northwind") ? jsonResponse(200, sampleReport) : jsonResponse(404, {}));
    source.emit("done", { slug: "northwind-robotics" });
    expect(source.closed).toBe(true); // no reconnect loop after the job ends
    await waitFor(() => expect(router.state.location.pathname).toBe("/r/northwind-robotics"));
  });

  it("explains a failure and offers a new search", async () => {
    await renderAt("/jobs/j2");
    FakeEventSource.instances[0]!.emit("failed", { kind: "invalid_company", message: "'asdf' isn't a company." });
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("We couldn't find that company");
    expect(screen.getByText("'asdf' isn't a company.")).toBeInTheDocument();
    expect(screen.getByLabelText("Company name")).toBeInTheDocument();
  });
});

describe("ReportPage", () => {
  it("renders a report with its sections and citations", async () => {
    handler = () => jsonResponse(200, sampleReport);
    await renderAt("/r/northwind-robotics");
    expect(await screen.findByRole("heading", { level: 1, name: "Northwind Robotics" })).toBeInTheDocument();
    for (const name of ["Key findings", "Competitive positioning", "Company profiles", "SWOT analysis", "Risks and threats", "Recommendations", "Sources"]) {
      expect(screen.getByRole("heading", { level: 2, name })).toBeInTheDocument();
    }
    expect(screen.getAllByRole("link", { name: /^Source 3:/ }).length).toBeGreaterThan(0);
    expect(document.getElementById("source-9")).toHaveTextContent("Tailspin Dynamics bets on cheap picking robots");
    expect(document.title).toBe("Northwind Robotics competitor analysis · Compete");
  });

  const meta = (model: string) => jsonResponse(200, { version: "v0.1.3-abc1234", model });
  const fresh = { ...sampleReport, generated_at: new Date().toISOString() };

  it("offers regeneration with the current model when another model wrote the report", async () => {
    let posted: unknown = null;
    handler = (url, init) => {
      if (url === "/api/meta") return meta("gpt-6-luna");
      if (init?.method === "POST") {
        posted = JSON.parse(String(init.body));
        return jsonResponse(202, { status: "queued", job_id: "j9" });
      }
      return jsonResponse(200, { ...fresh, stats: { ...fresh.stats, model: "gpt-4o-mini" } });
    };
    const router = await renderAt("/r/northwind-robotics");
    await userEvent.click(await screen.findByRole("button", { name: "Regenerate with gpt-6-luna" }));
    expect(posted).toEqual({ company: "Northwind Robotics", refresh: true });
    await waitFor(() => expect(router.state.location.pathname).toBe("/jobs/j9"));
  });

  it("hides regeneration for a fresh report from the current model", async () => {
    handler = (url) => (url === "/api/meta" ? meta("gpt-6-luna") : jsonResponse(200, fresh));
    await renderAt("/r/northwind-robotics");
    await screen.findByRole("heading", { level: 1, name: "Northwind Robotics" });
    await waitFor(() => expect(screen.getByLabelText(/^Release /)).toBeInTheDocument()); // meta has loaded
    expect(screen.queryByRole("button", { name: /Regenerate/ })).not.toBeInTheDocument();
  });

  it("moves an old URL to the report's current address", async () => {
    handler = (url) => (url === "/api/reports/northwind-robotics-inc" ? jsonResponse(200, sampleReport) : jsonResponse(404, {}));
    const router = await renderAt("/r/northwind-robotics-inc");
    await waitFor(() => expect(router.state.location.pathname).toBe("/r/northwind-robotics"));
  });

  it("offers to generate a report that doesn't exist", async () => {
    await renderAt("/r/unknown-co");
    expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent("No report for this company yet");
    expect(screen.getByLabelText("Company name")).toBeInTheDocument();
  });
});

describe("Access code", () => {
  const lockedHandler = (accepted: string): Handler => {
    let unlocked = false;
    return (url, init) => {
      if (url === "/api/access" && init?.method === "POST") {
        const { code } = JSON.parse(String(init.body)) as { code: string };
        if (code !== accepted) return jsonResponse(401, { detail: "That code isn't right." });
        unlocked = true;
        return new Response(null, { status: 204 });
      }
      if (url === "/api/access") return jsonResponse(200, { required: true, granted: unlocked });
      if (!unlocked) return jsonResponse(401, { detail: "Enter the access code to continue." });
      return url === "/api/reports" ? jsonResponse(200, sampleList) : jsonResponse(404, { detail: "Not found." });
    };
  };
  const calledReports = () => vi.mocked(fetch).mock.calls.some(([url]) => url === "/api/reports");

  it("shows only the lock screen until the right code is entered", async () => {
    handler = lockedHandler("open-sesame");
    await renderAt("/");
    const input = await screen.findByLabelText("Access code");
    expect(screen.queryByRole("search")).not.toBeInTheDocument();
    expect(calledReports()).toBe(false);

    await userEvent.type(input, "nope");
    await userEvent.click(screen.getByRole("button", { name: "Unlock" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("That code isn't right.");
    expect(screen.queryByRole("search")).not.toBeInTheDocument();

    await userEvent.clear(input);
    await userEvent.type(input, "open-sesame{Enter}");
    await screen.findByRole("link", { name: /^Northwind Robotics/ });
    expect(screen.getByRole("search")).toBeInTheDocument();
  });

  it("opens straight away when no code is required or it was already entered", async () => {
    handler = (url) =>
      url === "/api/access"
        ? jsonResponse(200, { required: true, granted: true })
        : url === "/api/reports"
          ? jsonResponse(200, sampleList)
          : jsonResponse(404, {});
    await renderAt("/");
    await screen.findByRole("link", { name: /^Northwind Robotics/ });
    expect(screen.queryByLabelText("Access code")).not.toBeInTheDocument();
  });

  it("re-locks when the API says the access cookie is no longer valid", async () => {
    handler = (url) =>
      url === "/api/access"
        ? jsonResponse(200, { required: true, granted: true })
        : jsonResponse(401, { detail: "Enter the access code to continue." });
    await renderAt("/");
    expect(await screen.findByLabelText("Access code")).toBeInTheDocument();
  });
});
