import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetMetaCache } from "../hooks/useMeta";
import { routes } from "../routes";
import type { AccessCode } from "../api/types";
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

// The job page's progress stream, once the page has opened it (rendering can lag on a busy CI runner).
const eventSource = async () => {
  await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThan(0));
  return FakeEventSource.instances[0]!;
};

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
    await userEvent.type(screen.getByLabelText("Company website"), "northwind.example{enter}");
    await waitFor(() => expect(router.state.location.pathname).toBe("/r/northwind-robotics"));
  });

  it("follows a queued job", async () => {
    handler = (_url, init) =>
      init?.method === "POST" ? jsonResponse(202, { status: "queued", job_id: "j1" }) : jsonResponse(200, sampleList);
    const router = await renderAt("/");
    await userEvent.type(screen.getByLabelText("Company website"), "acme.com{enter}");
    await waitFor(() => expect(router.state.location.pathname).toBe("/jobs/j1"));
  });

  it("asks for the company's website, and sends what was typed", async () => {
    const posted: unknown[] = [];
    handler = (_url, init) => {
      if (init?.method === "POST") {
        posted.push(JSON.parse(String(init.body)));
        return jsonResponse(202, { status: "queued", job_id: "j1" });
      }
      return jsonResponse(200, sampleList);
    };
    const router = await renderAt("/");
    const field = screen.getByLabelText("Company website");
    expect(field).toHaveAttribute("placeholder", "Company website, e.g. nvidia.com");
    await userEvent.type(field, "NVIDIA{enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("Enter the company's website, like nvidia.com.");
    expect(posted).toEqual([]);

    await userEvent.clear(field);
    await userEvent.type(field, "https://www.nvidia.com/en-us/{enter}");
    await waitFor(() => expect(router.state.location.pathname).toBe("/jobs/j1"));
    expect(posted).toEqual([{ website: "https://www.nvidia.com/en-us/", refresh: false }]);
  });

  it("explains rate limits with the retry time", async () => {
    handler = (_url, init) =>
      init?.method === "POST"
        ? jsonResponse(429, { detail: "You can generate 3 new reports per hour." }, { "Retry-After": "600" })
        : jsonResponse(200, sampleList);
    await renderAt("/");
    await userEvent.type(screen.getByLabelText("Company website"), "acme.com{enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("3 new reports per hour. Try again in about 10 minutes.");
  });
});

describe("JobPage", () => {
  it("shows live progress and opens the report when done", async () => {
    const router = await renderAt("/jobs/j1");
    const source = await eventSource();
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

  it("tells signed-in people the PDF will be emailed, and guests nothing", async () => {
    const access = (identity: unknown, report_emails = true) => (url: string) =>
      url === "/api/access"
        ? jsonResponse(200, { required: true, granted: true, role: "visitor", google: true, email: true, report_emails, identity })
        : jsonResponse(404, {});
    for (const [identity, emails, shown] of [
      [{ kind: "google", name: "Jane Doe", email: "jane@acme.example" }, true, true],
      [{ kind: "email", name: "Sam Lee", email: "sam@acme.example" }, true, true],
      [{ kind: "guest", name: "Guest", email: "" }, true, false],
      [{ kind: "google", name: "Jane Doe", email: "jane@acme.example" }, false, false],
    ] as const) {
      handler = access(identity, emails);
      const { unmount } = render(<RouterProvider router={createMemoryRouter(routes, { initialEntries: ["/jobs/j9"] })} />);
      await eventSource();
      await screen.findByRole("heading", { level: 1 });
      const note = screen.queryByText(/we'll also email the PDF to/);
      if (shown) expect(note).toHaveTextContent(`we'll also email the PDF to ${identity.email}`);
      else expect(note).not.toBeInTheDocument();
      unmount();
      FakeEventSource.instances.length = 0;
    }
  });

  it("explains a failure and offers a new search", async () => {
    await renderAt("/jobs/j2");
    (await eventSource()).emit("failed", { kind: "invalid_company", message: "'asdf' isn't a company." });
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("We couldn't find that company");
    expect(screen.getByText("'asdf' isn't a company.")).toBeInTheDocument();
    expect(screen.getByLabelText("Company website")).toBeInTheDocument();
  });

  it("says which service failed, at which step, what to do, and what the provider said", async () => {
    await renderAt("/jobs/j3");
    (await eventSource()).emit("failed", {
      kind: "service",
      message: "All 12 web searches failed. The web search service (Tavily) has run out of credits for this billing period.",
      hint: "No new reports can run until the plan renews or is topped up. Cached reports still open.",
      detail: "Tavily answered HTTP 432: This request exceeds your plan's set usage limit.",
      step: "research",
      service: "Tavily",
    });
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("A service the report depends on failed");
    expect(screen.getByText(/has run out of credits/)).toBeInTheDocument();
    expect(screen.getByText(/until the plan renews/)).toBeInTheDocument();
    expect(screen.getByText("Research step")).toBeInTheDocument();
    expect(screen.getByText("Tavily")).toBeInTheDocument();
    expect(screen.getByText("j3")).toBeInTheDocument();
    expect(screen.getByText(/HTTP 432: This request exceeds/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy error details" })).toBeInTheDocument();
  });
});

describe("ReportPage", () => {
  it("saves the PDF the server makes: the same file the email attaches", async () => {
    const requested: string[] = [];
    handler = (url) => {
      requested.push(url);
      if (url.endsWith("/pdf"))
        return new Response("%PDF-1.7 test", { status: 200, headers: { "Content-Type": "application/pdf" } });
      return jsonResponse(200, sampleReport);
    };
    const created: Blob[] = [];
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: (b: Blob) => (created.push(b), "blob:pdf"), revokeObjectURL: () => {} }));
    const clicks: { href: string; download: string }[] = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      clicks.push({ href: this.href, download: this.download });
    });
    await renderAt("/r/northwind-robotics");
    const [button] = await screen.findAllByRole("button", { name: "Save as PDF" });
    await userEvent.click(button!);
    await waitFor(() => expect(clicks).toEqual([{ href: "blob:pdf", download: "northwind-robotics-competitor-analysis.pdf" }]));
    expect(requested).toContain("/api/reports/northwind-robotics/pdf");
    expect(await created[0]!.text()).toBe("%PDF-1.7 test");
    click.mockRestore();
  });

  it("says when the PDF couldn't be made", async () => {
    handler = (url) =>
      url.endsWith("/pdf") ? jsonResponse(503, { detail: "The server is busy. Try again in a minute." }) : jsonResponse(200, sampleReport);
    await renderAt("/r/northwind-robotics");
    const [button] = await screen.findAllByRole("button", { name: "Save as PDF" });
    await userEvent.click(button!);
    expect(await screen.findByText("The server is busy. Try again in a minute.")).toHaveAttribute("role", "alert");
  });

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

  it("says so, and offers regeneration, when a report profiled no competitors", async () => {
    const lonely = {
      ...sampleReport,
      generated_at: new Date().toISOString(),
      companies: sampleReport.companies.filter((c) => c.is_target),
    };
    handler = (url) => (url === "/api/meta" ? jsonResponse(200, { version: "v1", model: lonely.stats.model }) : jsonResponse(200, lonely));
    await renderAt("/r/northwind-robotics");
    expect(await screen.findByText("No competitors were profiled in this report")).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Scores by dimension, 1 to 10" })).not.toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Regenerate with fresh data" })).toBeInTheDocument();
  });

  const meta = (model: string) => jsonResponse(200, { version: "v0.1.3-abc1234", model });
  const fresh = { ...sampleReport, generated_at: new Date().toISOString() };

  it("links the company's official website, and regenerates an older report by its name", async () => {
    let posted: unknown = null;
    handler = (url, init) => {
      if (url === "/api/meta") return meta("gpt-6-luna");
      if (init?.method === "POST") {
        posted = JSON.parse(String(init.body));
        return jsonResponse(202, { status: "queued", job_id: "j9" });
      }
      return jsonResponse(200, { ...fresh, website: undefined, stats: { ...fresh.stats, model: "gpt-4o-mini" } });
    };
    await renderAt("/r/northwind-robotics");
    await userEvent.click(await screen.findByRole("button", { name: "Regenerate with gpt-6-luna" }));
    expect(posted).toEqual({ company: "Northwind Robotics", refresh: true });
    expect(screen.queryByRole("link", { name: /official website/ })).not.toBeInTheDocument();
  });

  it("shows the website a report was asked for", async () => {
    handler = (url) => (url === "/api/meta" ? meta("gpt-6-luna") : jsonResponse(200, fresh));
    await renderAt("/r/northwind-robotics");
    const link = await screen.findByRole("link", { name: /northwindrobotics\.example.*official website/ });
    expect(link).toHaveAttribute("href", "https://northwindrobotics.example");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });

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
    expect(posted).toEqual({ website: "northwindrobotics.example", refresh: true });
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

  it("explains a report that doesn't exist or isn't yours, and offers to generate one", async () => {
    await renderAt("/r/unknown-co");
    expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent("This report isn't available");
    expect(screen.getByText(/private to the account that made them/)).toBeInTheDocument();
    expect(screen.getByLabelText("Company website")).toBeInTheDocument();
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
        return jsonResponse(200, { role: "visitor" });
      }
      if (url === "/api/access") return jsonResponse(200, { required: true, granted: unlocked });
      if (!unlocked) {
        // Like the API: without a code, the featured (sample) reports only.
        if (url === "/api/reports") return jsonResponse(200, { featured: sampleList.featured, recent: [] });
        if (url === `/api/reports/${sampleReport.slug}`) return jsonResponse(200, sampleReport);
        if (url.startsWith("/api/reports/")) return jsonResponse(404, { detail: "There's no report at this link that you can open." });
        return jsonResponse(401, { detail: "Enter the access code to continue." });
      }
      return url === "/api/reports" ? jsonResponse(200, sampleList) : jsonResponse(404, { detail: "Not found." });
    };
  };

  it("shows only the lock screen until the right code is entered", async () => {
    handler = lockedHandler("open-sesame");
    await renderAt("/");
    const input = await screen.findByLabelText("Access code");
    expect(screen.queryByRole("search")).not.toBeInTheDocument();

    await userEvent.type(input, "nope");
    await userEvent.click(screen.getByRole("button", { name: "Unlock" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("That code isn't right.");
    expect(screen.queryByRole("search")).not.toBeInTheDocument();

    await userEvent.clear(input);
    await userEvent.type(input, "open-sesame{Enter}");
    await screen.findByRole("link", { name: /^Northwind Robotics/ });
    expect(screen.getByRole("search")).toBeInTheDocument();
  });

  it("links the sample reports, which open without a code", async () => {
    handler = lockedHandler("open-sesame");
    await renderAt("/");
    await userEvent.click(await screen.findByRole("link", { name: "Northwind Robotics" }));

    expect(await screen.findByRole("heading", { level: 1, name: "Northwind Robotics" })).toBeInTheDocument();
    expect(screen.getByText("Sample report.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Regenerate/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Sign out" })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("link", { name: "Enter access code" }));
    expect(await screen.findByLabelText("Access code")).toBeInTheDocument();
  });

  it("shows the landing page for any other report without a code", async () => {
    handler = lockedHandler("open-sesame");
    await renderAt("/r/someone-elses");
    expect(await screen.findByLabelText("Access code")).toBeInTheDocument();
    expect(screen.queryByText("Sample report.")).not.toBeInTheDocument();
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

describe("Sign out and admin", () => {
  const code: AccessCode = {
    id: "a1",
    code: "k7mq-x3vp-9tnd",
    comment: "Jane Doe, recruiter at Contoso",
    created_at: new Date(Date.now() - 50 * 3_600_000).toISOString(),
    last_used_at: new Date(Date.now() - 3 * 3_600_000).toISOString(),
    logins: 2,
    visits: 3,
    ips: [
      { ip: "192.0.2.50", count: 4, last_seen: new Date(Date.now() - 3 * 3_600_000).toISOString() },
      { ip: "203.0.113.9", count: 1, last_seen: new Date(Date.now() - 48 * 3_600_000).toISOString() },
    ],
    people: [{ name: "Jane Doe", email: "jane@contoso.example", last_seen: new Date(Date.now() - 3 * 3_600_000).toISOString() }],
    guests: 1,
  };
  const event = (overrides: Record<string, string | null>) => ({
    at: new Date().toISOString(),
    who: "code:a1",
    label: code.comment,
    ip: "192.0.2.50",
    user_agent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/140.0 Safari/537.36",
    detail: "",
    event: "login",
    ...overrides,
  });

  /** A server with the given role signed in; records the requests it gets. */
  const server = (role: "visitor" | "admin" | null) => {
    const state = { role, codes: [code], calls: [] as string[] };
    handler = (url, init) => {
      state.calls.push(`${init?.method ?? "GET"} ${url}`);
      if (url === "/api/access" && !init?.method) return jsonResponse(200, { required: true, granted: !!state.role, role: state.role });
      if (url === "/api/access/logout") {
        state.role = null;
        return new Response(null, { status: 204 });
      }
      if (url === "/api/admin/codes" && init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as { comment: string; code: string | null };
        const created = { ...code, id: "b2", code: body.code ?? "q4zr-h8wn-2xcf", comment: body.comment, last_used_at: null, logins: 0, visits: 0, ips: [], people: [], guests: 0 };
        state.codes = [created, ...state.codes];
        return jsonResponse(201, created);
      }
      if (url === "/api/admin/codes") return jsonResponse(200, state.codes);
      if (url.startsWith("/api/admin/codes/") && init?.method === "PATCH") {
        const changes = JSON.parse(String(init.body)) as Partial<AccessCode>;
        state.codes = state.codes.map((c) => (url.endsWith(c.id) ? { ...c, ...changes } : c));
        return jsonResponse(200, state.codes.find((c) => url.endsWith(c.id)));
      }
      if (url.startsWith("/api/admin/codes/") && init?.method === "DELETE") {
        state.codes = state.codes.filter((c) => !url.endsWith(c.id));
        return new Response(null, { status: 204 });
      }
      if (url === "/api/admin/keys" && !init?.method) {
        return jsonResponse(200, [
          {
            id: "k1", name: "Sales dashboard", account: "google:1001", created_at: new Date().toISOString(), created_by: "self",
            hint: "cmp_live_Ab3x…", last_used_at: null, last_ip: null, requests: 12, reports_started: 2,
          },
        ]);
      }
      if (url === "/api/admin/keys" && init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as { name: string; account: string };
        return jsonResponse(201, {
          id: "k2", name: body.name, account: body.account, created_at: new Date().toISOString(), created_by: "admin",
          hint: "cmp_live_Zz9q…", last_used_at: null, last_ip: null, requests: 0, reports_started: 0, secret: "cmp_live_Zz9qSECRET",
        });
      }
      if (url === "/api/admin/plan-requests") {
        return jsonResponse(200, [
          {
            id: "p1", plan: "pro", billing: "annual", email: "lee@fabrikam.example", name: "Lee", company: "Fabrikam",
            note: "We track 6 rivals.", created_at: new Date().toISOString(), account: null, ip: "198.51.100.9",
          },
        ]);
      }
      if (url === "/api/admin/accounts") {
        return jsonResponse(200, [
          {
            key: "google:1001", kind: "google", name: "Jane Doe", email: "jane@contoso.example",
            first_seen: new Date(Date.now() - 86_400_000).toISOString(), last_seen: new Date().toISOString(),
            sign_ins: 2, visits: 3, views: 4,
            reports: [
              { slug: "northwind-robotics", generated_at: new Date().toISOString(), company: "Northwind Robotics" },
              { slug: "tailspin-toys", generated_at: new Date().toISOString(), company: null },
            ],
          },
          {
            key: "guest", kind: "guest", name: "Guest", email: "", first_seen: null, last_seen: new Date().toISOString(),
            sign_ins: 5, visits: 9, views: 6, reports: [],
          },
        ]);
      }
      if (url === "/api/admin/log") {
        return jsonResponse(200, [
          event({ event: "view_report", detail: "northwind-robotics" }),
          event({ event: "failed", who: null, label: "Wrong code", ip: "198.51.100.23", user_agent: "curl/8.7" }),
          event({ event: "google", person: "Jane Doe", email: "jane@contoso.example" }),
          event({}),
        ]);
      }
      if (url.endsWith("/featured") && init?.method === "PUT") return new Response(null, { status: 204 });
      if (url === `/api/reports/${sampleReport.slug}`) return jsonResponse(200, sampleReport);
      return url === "/api/reports" ? jsonResponse(200, sampleList) : jsonResponse(404, { detail: "Not found." });
    };
    return state;
  };

  it("lets the admin make a report a public sample, and only the admin", async () => {
    const state = server("admin");
    await renderAt(`/r/${sampleReport.slug}`); // featured in sampleList
    const toggle = await screen.findByRole("button", { name: /Public sample/ });
    expect(toggle).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(toggle);
    expect(await screen.findByRole("button", { name: "Make it a public sample" })).toHaveAttribute("aria-pressed", "false");
    expect(state.calls).toContain(`PUT /api/admin/reports/${sampleReport.slug}/featured`);
  });

  it("doesn't offer visitors the public-sample button", async () => {
    server("visitor");
    await renderAt(`/r/${sampleReport.slug}`);
    await screen.findByRole("heading", { level: 1, name: sampleReport.company });
    expect(screen.queryByRole("button", { name: /public sample/i })).not.toBeInTheDocument();
  });

  it("signs out to the lock screen", async () => {
    const state = server("visitor");
    await renderAt("/");
    expect(screen.queryByRole("link", { name: "Admin" })).not.toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(await screen.findByLabelText("Access code")).toBeInTheDocument();
    expect(state.calls).toContain("POST /api/access/logout");
  });

  it("calls a visitor's list their own reports", async () => {
    server("visitor");
    await renderAt("/");
    expect(await screen.findByRole("heading", { name: "Your Reports" })).toBeInTheDocument();
  });

  it("hides sign out when the app is open", async () => {
    await renderAt("/");
    await screen.findByRole("link", { name: /^Northwind Robotics/ });
    expect(screen.queryByRole("button", { name: "Sign out" })).not.toBeInTheDocument();
  });

  it("sends visitors who reach the admin page to the home page", async () => {
    const state = server("visitor");
    const router = await renderAt("/admin");
    await screen.findByRole("link", { name: /^Northwind Robotics/ });
    expect(router.state.location.pathname).toBe("/");
    expect(state.calls.some((c) => c.includes("/api/admin/"))).toBe(false);
  });

  it("sends everyone to the home page from /admin when the app is open", async () => {
    const router = await renderAt("/admin");
    await screen.findByRole("link", { name: /^Northwind Robotics/ });
    expect(router.state.location.pathname).toBe("/");
  });

  it("shows the admin who asked for which plan", async () => {
    server("admin");
    await renderAt("/admin/plans");
    const section = await screen.findByRole("region", { name: "Plan requests" });
    expect(within(section).getByText("Pro")).toBeInTheDocument();
    expect(within(section).getByText(/annual/)).toBeInTheDocument();
    expect(within(section).getByRole("link", { name: "lee@fabrikam.example" })).toHaveAttribute("href", "mailto:lee@fabrikam.example");
    expect(within(section).getByText("We track 6 rivals.")).toBeInTheDocument();
  });

  it("lets the admin issue an API key for any account and lists everyone's", async () => {
    const state = server("admin");
    await renderAt("/admin/keys");
    const section = await screen.findByRole("region", { name: "API keys" });
    expect(within(section).getByText("Sales dashboard")).toBeInTheDocument();
    expect(within(section).getByText("jane@contoso.example")).toBeInTheDocument();

    await userEvent.selectOptions(within(section).getByLabelText("Account"), "guest");
    await userEvent.type(within(section).getByLabelText("Key name"), "Shared demo");
    await userEvent.click(within(section).getByRole("button", { name: "Issue key" }));
    expect(await within(section).findByText("cmp_live_Zz9qSECRET")).toBeInTheDocument();
    expect(state.calls).toContain("POST /api/admin/keys");
  });

  it("lets the admin create a code and see who did what", async () => {
    const state = server("admin");
    await renderAt("/");
    await userEvent.click(await screen.findByRole("link", { name: "Admin" }));
    await screen.findByRole("heading", { level: 1, name: "Overview" });
    const nav = screen.getAllByRole("navigation", { name: "Admin sections" }).at(-1)!; // the sidebar
    await userEvent.click(within(nav).getByRole("link", { name: /^Access codes/ }));
    await screen.findByRole("heading", { level: 1, name: /^Access codes/ });

    const jane = await screen.findByRole("listitem", { name: "Jane Doe, recruiter at Contoso" });
    expect(within(jane).getByLabelText("Sign-in link for Jane Doe, recruiter at Contoso")).toHaveValue(
      `${window.location.origin}/?code=k7mq-x3vp-9tnd`,
    );
    expect(within(jane).getByText("192.0.2.50")).toBeInTheDocument();
    expect(within(jane).getByText("203.0.113.9")).toBeInTheDocument();
    expect(within(jane).getByText("Sign-ins").nextSibling).toHaveTextContent("2");
    expect(within(jane).getByText("Visits").nextSibling).toHaveTextContent("3");
    expect(within(jane).getByRole("link", { name: "jane@contoso.example" })).toHaveAttribute("href", "mailto:jane@contoso.example");
    expect(within(jane).getByText("Guest")).toBeInTheDocument();

    await userEvent.click(within(nav).getByRole("link", { name: /^Accounts/ }));
    const accounts = await screen.findByRole("region", { name: "Accounts" });
    const janeRow = within(accounts).getByRole("link", { name: "jane@contoso.example" }).closest("tr")!;
    expect(within(janeRow).getByRole("link", { name: "Northwind Robotics" })).toHaveAttribute("href", "/r/northwind-robotics");
    expect(within(janeRow).getByText("tailspin-toys")).toBeInTheDocument(); // expired: no link
    const guestRow = within(accounts).getByText("No email: didn't sign in").closest("tr")!;
    expect(within(guestRow).getByText("5")).toBeInTheDocument();
    expect(within(accounts).getByRole("button", { name: "Copy 1 email" })).toBeInTheDocument();

    await userEvent.click(within(nav).getByRole("link", { name: /^Activity/ }));
    const activity = await screen.findByRole("region", { name: "Activity" });
    expect(within(activity).getByRole("link", { name: "northwind-robotics" })).toHaveAttribute("href", "/r/northwind-robotics");
    expect(within(activity).getAllByText("Chrome on macOS")).toHaveLength(3);
    expect(within(activity).getByText("Signed in with Google")).toBeInTheDocument();
    expect(within(activity).getByText("Jane Doe · jane@contoso.example")).toBeInTheDocument();
    expect(within(activity).getByText("Bot or script")).toBeInTheDocument();
    expect(within(activity).getByText("198.51.100.23")).toBeInTheDocument();

    await userEvent.selectOptions(within(activity).getByRole("combobox"), "Wrong code");
    expect(within(activity).getAllByRole("row")).toHaveLength(2); // header + one

    await userEvent.click(within(nav).getByRole("link", { name: /^Access codes/ }));
    await userEvent.type(await screen.findByLabelText("Who is it for?"), "Sam Lee, hiring manager at Fabrikam");
    await userEvent.type(screen.getByLabelText("Code (optional)"), "fabrikam-2026");
    await userEvent.click(screen.getByRole("button", { name: "Create code" }));
    expect(state.calls).toContain("POST /api/admin/codes");
    const links = await screen.findAllByLabelText("Sign-in link for Sam Lee, hiring manager at Fabrikam");
    expect(links[0]).toHaveValue(`${window.location.origin}/?code=fabrikam-2026`);

    // Editing the new code updates the "Ready for …" box too, so it never shows a dead link.
    const sam = await screen.findByRole("listitem", { name: "Sam Lee, hiring manager at Fabrikam" });
    await userEvent.click(within(sam).getByRole("button", { name: /^Edit code/ }));
    const form = screen.getByRole("form", { name: /^Edit code/ });
    await userEvent.clear(within(form).getByLabelText("Code"));
    await userEvent.type(within(form).getByLabelText("Code"), "sam-fabrikam");
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      screen
        .getAllByLabelText("Sign-in link for Sam Lee, hiring manager at Fabrikam")
        .forEach((input) => expect(input).toHaveValue(`${window.location.origin}/?code=sam-fabrikam`)),
    );
  });

  it("has a section for each part of the admin panel, each at its own address", async () => {
    server("admin");
    const router = await renderAt("/admin");
    expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
    const nav = screen.getAllByRole("navigation", { name: "Admin sections" }).at(-1)!;
    expect(within(nav).getAllByRole("link").map((l) => l.textContent?.replace(/\d+$/, ""))).toEqual([
      "Overview", "Access codes", "Accounts", "Activity", "Report history", "API keys", "Plan requests",
    ]);
    expect(within(nav).getByRole("link", { name: "Overview" })).toHaveAttribute("aria-current", "page");

    // The overview links to each section, with its count.
    const card = await screen.findByRole("link", { name: /^Plan requests\s*1\s*Plans people chose/ }); // the overview card
    await userEvent.click(card);
    expect(router.state.location.pathname).toBe("/admin/plans");
    expect(await screen.findByRole("heading", { level: 1, name: /^Plan requests/ })).toBeInTheDocument();
    expect(within(nav).getByRole("link", { name: /^Plan requests/ })).toHaveAttribute("aria-current", "page");
    expect(screen.queryByRole("region", { name: "Accounts" })).not.toBeInTheDocument(); // one section at a time
    expect(document.title).toBe("Plan requests · Admin · Compete");
  });

  it("opens a code's activity in the Activity section, filtered to that code", async () => {
    server("admin");
    const router = await renderAt("/admin/codes");
    const jane = await screen.findByRole("listitem", { name: "Jane Doe, recruiter at Contoso" });
    await userEvent.click(within(jane).getByRole("button", { name: /activity/i }));
    expect(router.state.location.pathname).toBe("/admin/activity");
    const activity = await screen.findByRole("region", { name: "Activity" });
    expect(within(activity).getByRole("combobox")).toHaveValue("code:a1");
  });

  it("sends an unknown admin section to the overview", async () => {
    server("admin");
    const router = await renderAt("/admin/nope");
    await screen.findByRole("heading", { level: 1, name: "Overview" });
    expect(router.state.location.pathname).toBe("/admin");
  });

  it("lets the admin give an account a plan", async () => {
    const state = server("admin");
    await renderAt("/admin/accounts");
    const picker = await screen.findByLabelText("Plan for jane@contoso.example");
    expect(picker).toHaveValue("starter");
    await userEvent.selectOptions(picker, "team");
    await waitFor(() => expect(state.calls).toContain("PUT /api/admin/accounts/google%3A1001/plan"));
  });

  it("copies a code's sign-in link", async () => {
    server("admin");
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    await renderAt("/admin/codes");
    const jane = await screen.findByRole("listitem", { name: "Jane Doe, recruiter at Contoso" });
    await userEvent.click(within(jane).getByRole("button", { name: "Copy link" }));
    expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/?code=k7mq-x3vp-9tnd`);
    expect(within(jane).getByRole("button", { name: "Copied" })).toBeInTheDocument();
  });

  it("edits and deletes a code", async () => {
    const state = server("admin");
    vi.stubGlobal("confirm", () => true);
    await renderAt("/admin/codes");
    let jane = await screen.findByRole("listitem", { name: "Jane Doe, recruiter at Contoso" });
    await userEvent.click(within(jane).getByRole("button", { name: "Edit code for Jane Doe, recruiter at Contoso" }));
    const form = screen.getByRole("form", { name: "Edit code for Jane Doe, recruiter at Contoso" });
    await userEvent.clear(within(form).getByLabelText("Who is it for?"));
    await userEvent.type(within(form).getByLabelText("Who is it for?"), "Jane Doe, Contoso");
    await userEvent.clear(within(form).getByLabelText("Code"));
    await userEvent.type(within(form).getByLabelText("Code"), "jane-contoso");
    expect(within(form).getByText(/The old code and link stop working/)).toBeInTheDocument();
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));

    jane = await screen.findByRole("listitem", { name: "Jane Doe, Contoso" });
    expect(within(jane).getByLabelText("Sign-in link for Jane Doe, Contoso")).toHaveValue(`${window.location.origin}/?code=jane-contoso`);
    expect(state.calls).toContain("PATCH /api/admin/codes/a1");

    await userEvent.click(within(jane).getByRole("button", { name: "Delete code for Jane Doe, Contoso" }));
    await waitFor(() => expect(screen.queryByRole("listitem", { name: "Jane Doe, Contoso" })).not.toBeInTheDocument());
    expect(state.calls).toContain("DELETE /api/admin/codes/a1");
  });

  it("signs in from a link and drops the code from the address", async () => {
    let unlockedWith: string | null = null;
    handler = (url, init) => {
      if (url === "/api/access" && init?.method === "POST") {
        unlockedWith = (JSON.parse(String(init.body)) as { code: string }).code;
        return jsonResponse(200, { role: "visitor" });
      }
      if (url === "/api/access") return jsonResponse(200, { required: true, granted: unlockedWith !== null, role: "visitor" });
      return url === "/api/reports" ? jsonResponse(200, sampleList) : jsonResponse(404, {});
    };
    const router = await renderAt("/?code=k7mq-x3vp-9tnd");
    await screen.findByRole("link", { name: /^Northwind Robotics/ });
    expect(unlockedWith).toBe("k7mq-x3vp-9tnd");
    expect(router.state.location.search).toBe("");
  });
});

describe("Google or guest", () => {
  /** Signed in with a visitor code; Google sign-in set up; records requests. */
  const server = (opts: { role?: "visitor" | "admin"; identity?: unknown; google?: boolean } = {}) => {
    const state = { identity: opts.identity ?? null, calls: [] as string[] };
    handler = (url, init) => {
      state.calls.push(`${init?.method ?? "GET"} ${url}`);
      if (url === "/api/access" && !init?.method)
        return jsonResponse(200, { required: true, granted: true, role: opts.role ?? "visitor", google: opts.google ?? true, identity: state.identity });
      if (url === "/api/access/guest") {
        state.identity = { kind: "guest", name: "Guest", email: "" };
        return new Response(null, { status: 204 });
      }
      return url === "/api/reports" ? jsonResponse(200, sampleList) : jsonResponse(404, { detail: "Not found." });
    };
    return state;
  };

  it("asks visitors to sign in with Google or continue as a guest", async () => {
    const state = server();
    await renderAt("/r/northwind-robotics");
    await screen.findByRole("heading", { name: "Welcome in" });
    expect(screen.getByRole("link", { name: "Continue with Google" })).toHaveAttribute(
      "href",
      "/api/access/google?next=%2Fr%2Fnorthwind-robotics",
    );
    expect(state.calls).not.toContain("GET /api/reports/northwind-robotics");

    await userEvent.click(screen.getByRole("button", { name: "Continue as guest" }));
    expect(state.calls).toContain("POST /api/access/guest");
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Welcome in" })).not.toBeInTheDocument());
  });

  it("doesn't ask again once they chose, or the admin, or when Google isn't set up", async () => {
    for (const opts of [
      { identity: { kind: "google", name: "Jane Doe", email: "jane@contoso.example" } },
      { identity: { kind: "guest", name: "Guest", email: "" } },
      { role: "admin" as const },
      { google: false },
    ]) {
      server(opts);
      const { unmount } = render(<RouterProvider router={createMemoryRouter(routes, { initialEntries: ["/"] })} />);
      await screen.findByRole("link", { name: /^Northwind Robotics/ });
      expect(screen.queryByRole("heading", { name: "Welcome in" })).not.toBeInTheDocument();
      unmount();
    }
  });

  it("shows who is signed in: the Google email, or Guest", async () => {
    server({ identity: { kind: "google", name: "Jane Doe", email: "jane@contoso.example" } });
    const { unmount } = render(<RouterProvider router={createMemoryRouter(routes, { initialEntries: ["/"] })} />);
    expect(await screen.findByText("jane@contoso.example")).toBeInTheDocument();
    expect(screen.getByTitle(/Signed in with Google as Jane Doe/)).toHaveTextContent("Signed in as jane@contoso.example");
    unmount();

    server();
    await renderAt("/");
    await userEvent.click(await screen.findByRole("button", { name: "Continue as guest" }));
    expect(await screen.findByTitle("Signed in as a guest")).toHaveTextContent("Signed in as Guest");
  });

  it("explains a cancelled Google sign-in and tidies the address", async () => {
    server();
    const router = await renderAt("/?google=cancelled");
    expect(await screen.findByRole("alert")).toHaveTextContent("Google sign-in was cancelled.");
    expect(router.state.location.search).toBe("");
  });

  it("shows the welcome screen right after the access code", async () => {
    let unlocked = false;
    handler = (url, init) => {
      if (url === "/api/access" && init?.method === "POST") {
        unlocked = true;
        return jsonResponse(200, { role: "visitor" });
      }
      if (url === "/api/access") return jsonResponse(200, { required: true, granted: unlocked, role: unlocked ? "visitor" : null, google: true, identity: null });
      return jsonResponse(401, { detail: "Enter the access code to continue." });
    };
    await renderAt("/");
    await userEvent.type(await screen.findByLabelText("Access code"), "open-sesame{Enter}");
    expect(await screen.findByRole("heading", { name: "Welcome in" })).toBeInTheDocument();
  });
});

describe("Email accounts", () => {
  /** Signed in with a visitor code; accounts set up (Google optional). Jane has an account;
   * every emailed code is 123456. */
  const server = (opts: { google?: boolean } = {}) => {
    const state = { identity: null as unknown, calls: [] as { url: string; body: Record<string, string> }[], password: "correct horse battery" };
    handler = (url, init) => {
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, string>) : {};
      state.calls.push({ url, body });
      const signIn = (name: string, email: string) => {
        state.identity = { kind: "email", name, email };
        return new Response(null, { status: 204 });
      };
      if (url === "/api/access" && !init?.method)
        return jsonResponse(200, { required: true, granted: true, role: "visitor", google: opts.google ?? false, email: true, identity: state.identity });
      if (url === "/api/access/account/login")
        return body.email === "jane@acme.example" && body.password === state.password
          ? signIn("Jane Doe", body.email)
          : jsonResponse(400, { detail: "That email and password don't match. Check them, or reset your password." });
      if (url === "/api/access/account/register")
        return body.password === "password123456"
          ? jsonResponse(422, { detail: "This password has appeared in a data breach, so attackers try it first. Choose a different one." })
          : jsonResponse(202, { token: "t".repeat(43), expires_in_seconds: 900, resend_after_seconds: 60 });
      if (url === "/api/access/account/confirm")
        return body.code === "123456" ? signIn("Sam Lee", "sam@acme.example") : jsonResponse(400, { detail: "That code isn't right, or it has expired." });
      if (url === "/api/access/account/reset") return jsonResponse(202, { expires_in_seconds: 900, resend_after_seconds: 60 });
      if (url === "/api/access/account/reset/finish") {
        if (body.code !== "123456") return jsonResponse(400, { detail: "That code isn't right, or it has expired." });
        state.password = body.password ?? "";
        return signIn("Jane Doe", body.email ?? "");
      }
      return url === "/api/reports" ? jsonResponse(200, sampleList) : jsonResponse(404, { detail: "Not found." });
    };
    return state;
  };
  const calls = (state: ReturnType<typeof server>, path: string) => state.calls.filter((c) => c.url === `/api/access/account/${path}`);

  it("signs in with an email and password", async () => {
    const state = server();
    await renderAt("/");
    await screen.findByRole("heading", { name: "Welcome in" });
    expect(screen.queryByRole("link", { name: "Continue with Google" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in", pressed: true })).toBeInTheDocument();

    const email = screen.getByLabelText("Email");
    const password = screen.getByLabelText("Password");
    expect(email).toHaveAttribute("autocomplete", "username");
    expect(password).toHaveAttribute("autocomplete", "current-password");
    expect(password).toHaveAttribute("type", "password");

    await userEvent.type(email, "jane@acme.example");
    await userEvent.type(password, "wrong password");
    // The "Sign in" tab comes first; the form's submit button is the last "Sign in".
    const submit = () => screen.getAllByRole("button", { name: "Sign in" }).at(-1)!;
    expect(submit()).toHaveAttribute("type", "submit");
    await userEvent.click(submit());
    expect(await screen.findByText(/don't match/)).toHaveAttribute("role", "alert");

    await userEvent.clear(password);
    await userEvent.type(password, "correct horse battery");
    await userEvent.click(submit());
    expect(await screen.findByTitle("Signed in with email as jane@acme.example")).toBeInTheDocument();
    expect(calls(state, "login").at(-1)?.body).toEqual({ email: "jane@acme.example", password: "correct horse battery" });
  });

  it("shows and hides the password", async () => {
    server();
    await renderAt("/");
    const password = await screen.findByLabelText("Password");
    await userEvent.click(screen.getByRole("button", { name: "Show password" }));
    expect(password).toHaveAttribute("type", "text");
    await userEvent.click(screen.getByRole("button", { name: "Hide password" }));
    expect(password).toHaveAttribute("type", "password");
  });

  it("creates an account and confirms the email address with a code", async () => {
    const state = server({ google: true });
    await renderAt("/");
    await screen.findByRole("heading", { name: "Welcome in" });
    expect(screen.getByRole("link", { name: "Continue with Google" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Continue as guest" })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Create account" }));
    const create = () => screen.getAllByRole("button", { name: "Create account" }).at(-1)!;
    await userEvent.type(screen.getByLabelText("Name"), "Sam Lee");
    await userEvent.type(screen.getByLabelText("Email"), "Sam@Acme.example");
    expect(screen.getByLabelText("Email")).toHaveAttribute("autocomplete", "email");
    expect(screen.getByLabelText("Password")).toHaveAttribute("autocomplete", "new-password");
    expect(screen.getByText(/At least 10 characters/)).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText("Password"), "short");
    expect(create()).toBeDisabled(); // too short to send

    await userEvent.clear(screen.getByLabelText("Password"));
    await userEvent.type(screen.getByLabelText("Password"), "password123456");
    await userEvent.click(create());
    expect(await screen.findByText(/appeared in a data breach/)).toHaveAttribute("role", "alert");

    await userEvent.clear(screen.getByLabelText("Password"));
    await userEvent.type(screen.getByLabelText("Password"), "tangerine submarine 42");
    await userEvent.click(create());
    expect(await screen.findByRole("heading", { name: "Confirm your email" })).toBeInTheDocument();
    expect(screen.getByText("sam@acme.example")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Send a new code in \d+s/ })).toBeDisabled();
    expect(calls(state, "register").at(-1)?.body).toEqual({ name: "Sam Lee", email: "Sam@Acme.example", password: "tangerine submarine 42" });

    const code = screen.getByLabelText("Code");
    expect(code).toHaveAttribute("autocomplete", "one-time-code");
    await userEvent.type(code, "111111");
    await userEvent.click(screen.getByRole("button", { name: "Confirm and sign in" }));
    expect(await screen.findByText(/That code isn't right/)).toHaveAttribute("role", "alert");
    await userEvent.clear(code);
    await userEvent.type(code, "123456");
    await userEvent.click(screen.getByRole("button", { name: "Confirm and sign in" }));
    expect(await screen.findByTitle("Signed in with email as sam@acme.example")).toBeInTheDocument();
    expect(calls(state, "confirm").at(-1)?.body).toEqual({ token: "t".repeat(43), code: "123456" });
  });

  it("resets a forgotten password", async () => {
    const state = server();
    await renderAt("/");
    await userEvent.click(await screen.findByRole("button", { name: "Forgot password?" }));
    expect(screen.getByRole("heading", { name: "Reset your password" })).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Email"), "jane@acme.example");
    await userEvent.click(screen.getByRole("button", { name: "Email me a reset code" }));

    expect(await screen.findByRole("heading", { name: "Set a new password" })).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Code"), "123456");
    expect(screen.getByLabelText("New password")).toHaveAttribute("autocomplete", "new-password");
    await userEvent.type(screen.getByLabelText("New password"), "a brand new passphrase");
    await userEvent.click(screen.getByRole("button", { name: "Set password and sign in" }));
    expect(await screen.findByTitle("Signed in with email as jane@acme.example")).toBeInTheDocument();
    expect(calls(state, "reset/finish").at(-1)?.body).toEqual({
      email: "jane@acme.example",
      code: "123456",
      password: "a brand new passphrase",
    });
  });

  it("lets an email account make API keys", async () => {
    handler = (url) =>
      url === "/api/access"
        ? jsonResponse(200, { required: true, granted: true, role: "visitor", email: true, identity: { kind: "email", name: "Jane Doe", email: "jane@acme.example" } })
        : url === "/api/keys"
          ? jsonResponse(200, [])
          : jsonResponse(200, sampleList);
    await renderAt("/keys");
    expect(await screen.findByRole("button", { name: "Make key" })).toBeInTheDocument();
  });
});

describe("Report history (admin)", () => {
  const version = (id: number, day: number, average: number, rivals: string[], scores: Record<string, number>) => ({
    id, slug: "nvidia", company: "NVIDIA", generated_at: `2026-11-${String(day).padStart(2, "0")}T09:00:00Z`, model: "gpt-6-luna",
    headline: `Headline of version ${id}`, sources: 10 + id, research_rounds: 2, duration_seconds: 60,
    scores, average, rivals: rivals.map((name) => ({ name, average: 6 })),
  });
  const dims = (n: number) => ({
    "Market position": n, "Product portfolio": n, "Technology & innovation": n,
    "Pricing power": n, "Operations & supply chain": n, "Brand & customer sentiment": n,
  });
  const history = {
    key: "nvidia", company: "NVIDIA", sector: "Semiconductors",
    versions: [version(1, 2, 6, ["AMD", "Intel"], dims(6)), version(2, 9, 7, ["AMD", "Broadcom"], dims(7)), version(3, 20, 8, ["AMD", "Broadcom"], dims(8))],
  };
  const companies = [
    { key: "nvidia", company: "NVIDIA", sector: "Semiconductors", versions: 3, first: "2026-11-02T09:00:00Z", last: "2026-11-20T09:00:00Z", latest_id: 3, latest_average: 8 },
    { key: "stripe", company: "Stripe", sector: "Payments", versions: 1, first: "2026-11-05T09:00:00Z", last: "2026-11-05T09:00:00Z", latest_id: 9, latest_average: 7 },
  ];
  const server = (opts: { archive?: boolean } = {}) => {
    const calls: string[] = [];
    handler = (url) => {
      calls.push(url);
      if (url === "/api/access") return jsonResponse(200, { required: true, granted: true, role: "admin", google: false, identity: null });
      if (url === "/api/admin/archive/companies")
        return opts.archive === false ? jsonResponse(404, { detail: "The report archive isn't set up here (ARCHIVE_PATH)." }) : jsonResponse(200, companies);
      if (url === "/api/admin/archive/companies/nvidia") return jsonResponse(200, history);
      if (url === "/api/admin/archive/reports/2") return jsonResponse(200, { ...sampleReport, company: "NVIDIA", generated_at: "2026-11-09T09:00:00Z" });
      if (url.startsWith("/api/admin/")) return jsonResponse(200, url.endsWith("/log") || url.endsWith("/codes") || url.endsWith("/accounts") || url.endsWith("/plan-requests") || url.endsWith("/keys") ? [] : {});
      return jsonResponse(200, sampleList);
    };
    return calls;
  };

  const stepper = () => screen.findByRole("group", { name: "Versions" });

  it("steps through a company's versions in order", async () => {
    server();
    const router = await renderAt("/admin/history");
    // The most recently updated company opens, at its newest version.
    expect(await stepper()).toHaveTextContent("Version 3 of 3");
    expect(screen.getByRole("button", { name: /^NVIDIA/ })).toHaveAttribute("aria-current", "true");
    expect(screen.getByText("Headline of version 3")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Newer/ })).toBeDisabled();

    await userEvent.click(screen.getByRole("button", { name: /Older/ }));
    await waitFor(async () => expect(await stepper()).toHaveTextContent("Version 2 of 3"));
    expect(screen.getByText("Headline of version 2")).toBeInTheDocument();
    expect(router.state.location.search).toBe("?company=nvidia&v=2");
    // What changed: a new rival, one dropped, and the score's rise.
    const card = screen.getByRole("article", { name: /^Version 2 of 3/ });
    expect(within(card).getByText("New")).toBeInTheDocument();
    expect(within(card).getByText("No longer compared: Intel")).toBeInTheDocument();
    expect(within(card).getAllByText(/▲/).length).toBeGreaterThan(0);
    expect(within(card).getByRole("link", { name: /Open full report/ })).toHaveAttribute("href", "/admin/archive/2?company=nvidia");

    // Arrow keys step too, and the timeline jumps straight to a version.
    screen.getByRole("button", { name: /Older/ }).focus();
    await userEvent.keyboard("{ArrowLeft}");
    await waitFor(async () => expect(await stepper()).toHaveTextContent("Version 1 of 3"));
    await userEvent.click(screen.getByRole("button", { name: /^Version 3,/ }));
    await waitFor(async () => expect(await stepper()).toHaveTextContent("Version 3 of 3"));

    // The table shows every dimension in every version.
    const table = screen.getByRole("region", { name: "Scores by version" });
    expect(within(table).getAllByRole("row")).toHaveLength(1 + 6 + 1); // header, dimensions, overall
  });

  it("finds a company by name", async () => {
    server();
    await renderAt("/admin/history");
    await stepper();
    await userEvent.type(screen.getByLabelText("Find a company"), "strip");
    const list = screen.getByRole("list", { name: "Companies" });
    expect(within(list).getAllByRole("button")).toHaveLength(1);
    expect(within(list).getByRole("button", { name: /^Stripe/ })).toBeInTheDocument();
  });

  it("opens an archived version in full, marked as archived", async () => {
    server();
    await renderAt("/admin/archive/2?company=nvidia");
    expect(await screen.findByRole("note")).toHaveTextContent("Archived version · Version 2 of 3");
    expect(screen.getByRole("link", { name: /Older · / })).toHaveAttribute("href", "/admin/archive/1?company=nvidia");
    expect(screen.getByRole("link", { name: /Newer · / })).toHaveAttribute("href", "/admin/archive/3?company=nvidia");
    expect(screen.getByRole("link", { name: "Report history" })).toHaveAttribute("href", "/admin/history?company=nvidia&v=2");
    expect(screen.getAllByRole("button", { name: "Save as PDF" }).length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: /Copy link/ })).not.toBeInTheDocument(); // live-only actions are gone
    expect(screen.queryByRole("button", { name: /Regenerate/ })).not.toBeInTheDocument();
  });

  it("explains when there's no archive", async () => {
    server({ archive: false });
    await renderAt("/admin/history");
    expect(await screen.findByRole("alert")).toHaveTextContent("The report archive isn't set up here");
  });
});

describe("Your report history", () => {
  const version = (id: number, day: number, average: number) => ({
    id, slug: "nvidia", company: "NVIDIA", generated_at: `2026-11-${String(day).padStart(2, "0")}T09:00:00Z`, model: "gpt-6-luna",
    headline: `Headline of version ${id}`, sources: 10, research_rounds: 2, duration_seconds: 60,
    scores: { "Market position": average }, average, rivals: [{ name: "AMD", average: 6 }],
  });
  const mine = { key: "nvidia", company: "NVIDIA", sector: "Semiconductors", versions: [version(4, 3, 6), version(7, 18, 8)] };
  const server = (role: "visitor" | "admin" = "visitor") => {
    const calls: string[] = [];
    handler = (url) => {
      calls.push(url);
      if (url === "/api/access")
        return jsonResponse(200, { required: true, granted: true, role, google: true, identity: role === "visitor" ? { kind: "google", name: "Jane", email: "jane@acme.example" } : null });
      if (url === "/api/history/companies")
        return jsonResponse(200, [{ key: "nvidia", company: "NVIDIA", sector: "Semiconductors", versions: 2, first: mine.versions[0]!.generated_at, last: mine.versions[1]!.generated_at, latest_id: 7, latest_average: 8 }]);
      if (url === "/api/history/companies/nvidia") return jsonResponse(200, mine);
      if (url.startsWith("/api/history/companies/")) return jsonResponse(404, { detail: "There's no report version here that you can open." });
      if (url === "/api/history/reports/4") return jsonResponse(200, { ...sampleReport, company: "NVIDIA", generated_at: "2026-11-03T09:00:00Z" });
      if (url === "/api/history/reports/4/pdf") return new Response("%PDF-1.7 old", { status: 200, headers: { "Content-Type": "application/pdf" } });
      if (url === `/api/reports/${sampleReport.slug}`) return jsonResponse(200, sampleReport);
      return jsonResponse(200, sampleList);
    };
    return calls;
  };

  it("shows your versions of a report, from your own history", async () => {
    const calls = server();
    await renderAt("/history");
    expect(await screen.findByRole("heading", { level: 1, name: "Report history" })).toBeInTheDocument();
    expect(await screen.findByRole("group", { name: "Versions" })).toHaveTextContent("Version 2 of 2");
    expect(calls).toContain("/api/history/companies/nvidia");
    expect(calls.some((c) => c.startsWith("/api/admin/"))).toBe(false); // never the admin's
    const card = screen.getByRole("article", { name: /^Version 2 of 2/ });
    expect(within(card).getByRole("link", { name: /Open full report/ })).toHaveAttribute("href", "/history/7?company=nvidia");
  });

  it("opens one of your versions in full, with its own PDF", async () => {
    const calls = server();
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: () => "blob:pdf", revokeObjectURL: () => {} }));
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    await renderAt("/history/4?company=nvidia");
    expect(await screen.findByRole("note")).toHaveTextContent("Archived version · Version 1 of 2");
    expect(screen.getByRole("link", { name: "Report history" })).toHaveAttribute("href", "/history?company=nvidia&v=4");
    expect(screen.getByRole("link", { name: /Newer · / })).toHaveAttribute("href", "/history/7?company=nvidia");
    await userEvent.click(screen.getAllByRole("button", { name: "Save as PDF" })[0]!);
    await waitFor(() => expect(calls).toContain("/api/history/reports/4/pdf"));
    click.mockRestore();
  });

  it("says when a report isn't in your history yet", async () => {
    server();
    await renderAt("/history?company=tesla");
    expect(await screen.findByText(/This report isn't in your history yet/)).toHaveAttribute("role", "status");
  });

  it("links a report to its version history, and the reports menu to yours", async () => {
    server();
    await renderAt(`/r/${sampleReport.slug}`);
    expect(await screen.findByRole("link", { name: "Version history" })).toHaveAttribute("href", `/history?company=${sampleReport.slug}`);
    await userEvent.click(screen.getByRole("button", { name: "Reports" }));
    expect(await screen.findByRole("link", { name: /Report history/ })).toHaveAttribute("href", "/history");
  });

  it("sends the admin to the full history", async () => {
    server("admin");
    await renderAt(`/r/${sampleReport.slug}`);
    expect(await screen.findByRole("link", { name: "Version history" })).toHaveAttribute("href", `/admin/history?company=${sampleReport.slug}`);
  });
});

describe("Get Started and Log in", () => {
  const locked = (accounts = { google: true, email: true }) => {
    let signedIn = false;
    const calls: string[] = [];
    handler = (url, init) => {
      calls.push(`${init?.method ?? "GET"} ${url}`);
      if (url === "/api/access/account/login" && init?.method === "POST") {
        signedIn = true;
        return new Response(null, { status: 204 });
      }
      if (url === "/api/access")
        return jsonResponse(200, {
          required: true, granted: signedIn, role: signedIn ? "visitor" : null, ...accounts,
          identity: signedIn ? { kind: "email", name: "Jane Doe", email: "jane@acme.example" } : null,
        });
      if (url === "/api/reports") return jsonResponse(200, signedIn ? sampleList : { featured: sampleList.featured, recent: [] });
      return signedIn ? jsonResponse(200, sampleList) : jsonResponse(401, { detail: "Enter the access code to continue." });
    };
    return calls;
  };

  it("offers Get Started and Log in on the landing page, not 'Have a code?'", async () => {
    locked();
    await renderAt("/");
    expect(await screen.findByRole("button", { name: "Get Started" })).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "Log in" }).at(0)!).toHaveAttribute("href", "/login");
    expect(screen.queryByText("Have a code?")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "No code? Request an invite" })).toHaveAttribute("href", "/pricing?plan=starter");
  });

  it("keeps the landing page light, and gives the theme back when it goes", async () => {
    locked();
    localStorage.setItem("theme", "dark");
    document.documentElement.dataset.theme = "dark"; // as public/theme.js does on load
    const router = await renderAt("/");
    await screen.findByRole("button", { name: "Get Started" });
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(screen.queryByRole("button", { name: /theme/i })).not.toBeInTheDocument();
    await router.navigate("/login");
    // The whole landing page unmounts here, which can be slow on a CI runner.
    await screen.findByRole("heading", { level: 1, name: "Log in" }, { timeout: 5000 });
    expect(document.documentElement.dataset.theme).toBe("dark");
    localStorage.removeItem("theme");
    delete document.documentElement.dataset.theme;
  });

  it("logs an existing account in without the access code", async () => {
    const calls = locked();
    const router = await renderAt("/login");
    expect(await screen.findByRole("heading", { level: 1, name: "Log in" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Access code")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Continue with Google/ })).toHaveAttribute("href", "/api/access/google?next=%2F");
    expect(screen.queryByRole("button", { name: "Create account" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Get Started" })).toHaveAttribute("href", "/");

    await userEvent.type(screen.getByLabelText("Email"), "jane@acme.example");
    await userEvent.type(screen.getByLabelText("Password"), "a long enough password");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/"));
    expect(calls).toContain("POST /api/access/account/login");
    expect(await screen.findByText("jane@acme.example")).toBeInTheDocument();
  });

  it("still offers Google and email on Log in after signing out", async () => {
    let signedIn = true;
    handler = (url) => {
      if (url === "/api/access/logout") {
        signedIn = false;
        return new Response(null, { status: 204 });
      }
      if (url === "/api/access")
        return jsonResponse(200, {
          required: true, granted: signedIn, role: signedIn ? "visitor" : null, google: true, email: true,
          identity: signedIn ? { kind: "email", name: "Jane Doe", email: "jane@acme.example" } : null,
        });
      return signedIn ? jsonResponse(200, sampleList) : jsonResponse(401, { detail: "Enter the access code to continue." });
    };
    const router = await renderAt("/");
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    await screen.findByRole("button", { name: "Get Started" });
    await router.navigate("/login");
    expect(await screen.findByRole("link", { name: /Continue with Google/ }, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toBeInTheDocument();
    expect(screen.queryByText(/isn't available/)).not.toBeInTheDocument();
  });

  it("says when a Google account hasn't signed up yet", async () => {
    locked();
    await renderAt("/login?google=unknown");
    expect(await screen.findByRole("alert")).toHaveTextContent(/no Compete account for that Google account/);
  });

  it("sends the free plan's Get Started to the start, and shows Log in on public pages", async () => {
    locked();
    const router = await renderAt("/pricing");
    const header = await screen.findByRole("banner");
    expect(within(header).getByRole("link", { name: "Log in" })).toHaveAttribute("href", "/login");
    expect(within(header).getByRole("link", { name: "Get Started" })).toHaveAttribute("href", "/");
    await userEvent.click(screen.getAllByRole("button", { name: "Get Started: Starter plan" }).at(0)!);
    await waitFor(() => expect(router.state.location.pathname).toBe("/"));
  });
});

describe("Plans, billing and your account", () => {
  const account = (over: Record<string, unknown> = {}) => ({
    account: "google:jane", kind: "google",
    plan: { plan: "starter", status: null, source: null, period_end: null, has_customer: false },
    usage: { month: "2026-11", used: 2, limit: 3 }, api: false, watches: 0, billing_enabled: true, ...over,
  });
  const server = (info: Record<string, unknown>, extra: (url: string, init?: RequestInit) => Response | undefined = () => undefined) => {
    const calls: string[] = [];
    handler = (url, init) => {
      calls.push(`${init?.method ?? "GET"} ${url}`);
      const custom = extra(url, init);
      if (custom) return custom;
      if (url === "/api/access")
        return jsonResponse(200, { required: true, granted: true, role: "visitor", google: true, email: true, identity: { kind: "google", name: "Jane Doe", email: "jane@acme.example" } });
      if (url === "/api/account") return jsonResponse(200, info);
      if (url === "/api/watches") return jsonResponse(200, []);
      if (url === `/api/reports/${sampleReport.slug}`) return jsonResponse(200, sampleReport);
      return jsonResponse(200, sampleList);
    };
    return calls;
  };
  const assign = () => {
    const to: string[] = [];
    vi.stubGlobal("location", { ...window.location, assign: (url: string) => to.push(url) });
    return to;
  };

  it("sends Pro to Stripe Checkout once billing is on", async () => {
    const calls = server(account(), (url) =>
      url === "/api/billing/checkout" ? jsonResponse(200, { url: "https://checkout.stripe.com/c/pay/cs_test" }) : undefined,
    );
    const to = assign();
    await renderAt("/pricing?plan=pro&billing=annual");
    await userEvent.click(await screen.findByRole("button", { name: /Continue to payment/ }));
    await waitFor(() => expect(to).toEqual(["https://checkout.stripe.com/c/pay/cs_test"]));
    expect(calls).toContain("POST /api/billing/checkout");
    expect(screen.getByText(/jane@acme.example/)).toBeInTheDocument();
  });

  it("asks guests to sign in before subscribing", async () => {
    server(account({ account: "guest", kind: "guest", plan: { plan: "guest", status: null, source: null, period_end: null, has_customer: false } }));
    await renderAt("/pricing?plan=pro");
    expect(await screen.findByRole("heading", { name: "Sign in to subscribe" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Continue to payment/ })).not.toBeInTheDocument();
  });

  it("shows Free beside your name in the header on the free plan", async () => {
    server(account());
    await renderAt("/account");
    const badge = await screen.findByTestId("plan-badge");
    expect(badge).toHaveTextContent("Free");
    expect(screen.getByRole("link", { name: /jane@acme\.example.*Free/ })).toHaveAttribute("href", "/account");
  });

  it("shows Pro in the header, and switches to it once a new subscription arrives", async () => {
    let paid = false;
    server(account(), (url) =>
      url === "/api/account"
        ? jsonResponse(200, account(paid ? { plan: { plan: "pro", status: "active", source: "stripe", period_end: null, has_customer: true } } : {}))
        : undefined,
    );
    await renderAt("/account?checkout=success");
    expect(await screen.findByTestId("plan-badge")).toHaveTextContent("Free");
    paid = true;
    await waitFor(() => expect(screen.getByTestId("plan-badge")).toHaveTextContent("Pro"), { timeout: 4000 });
  });

  it("shows no plan badge for guests", async () => {
    server(account({ account: "guest", kind: "guest", plan: { plan: "guest", status: null, source: null, period_end: null, has_customer: false } }), (url) =>
      url === "/api/access"
        ? jsonResponse(200, { required: true, granted: true, role: "visitor", google: true, email: true, identity: { kind: "guest", name: "Guest", email: "" } })
        : undefined,
    );
    await renderAt("/account");
    expect(await screen.findByText("Guest", { selector: "span" })).toBeInTheDocument();
    expect(screen.queryByTestId("plan-badge")).not.toBeInTheDocument();
  });

  it("shows your plan and this month's reports, with an upgrade", async () => {
    server(account());
    await renderAt("/account");
    expect(await screen.findByRole("heading", { level: 2, name: "Starter" })).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "New reports used this month" })).toHaveAttribute("aria-valuenow", "2");
    expect(screen.getByText("2 of 3")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Upgrade to Pro/ })).toHaveAttribute("href", "/pricing?plan=pro");
    expect(screen.getByText(/Monthly watches are part of Pro/)).toBeInTheDocument();
  });

  it("lets Pro manage billing and watched companies", async () => {
    const pro = account({
      plan: { plan: "pro", status: "active", source: "stripe", period_end: 1798000000, has_customer: true },
      usage: { month: "2026-11", used: 4, limit: 30 }, api: true, watches: 5,
    });
    const calls = server(pro, (url, init) => {
      if (url === "/api/billing/portal") return jsonResponse(200, { url: "https://billing.stripe.com/p/session/x" });
      if (url === "/api/watches" && !init?.method)
        return jsonResponse(200, [{ slug: "nvidia", company: "NVIDIA", added_at: "2026-11-01T00:00:00Z", next_at: "2026-12-01T00:00:00Z", last_run_at: null }]);
      if (url === "/api/watches/nvidia" && init?.method === "DELETE") return new Response(null, { status: 204 });
      return undefined;
    });
    const to = assign();
    await renderAt("/account");
    expect(await screen.findByRole("heading", { level: 2, name: "Pro" })).toBeInTheDocument();
    expect(screen.getByText(/Renews on/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Manage billing" }));
    await waitFor(() => expect(to).toEqual(["https://billing.stripe.com/p/session/x"]));
    expect(await screen.findByRole("link", { name: "NVIDIA" })).toHaveAttribute("href", "/r/nvidia");
    await userEvent.click(screen.getByRole("button", { name: "Stop watching NVIDIA" }));
    await waitFor(() => expect(screen.queryByRole("link", { name: "NVIDIA" })).not.toBeInTheDocument());
    expect(calls).toContain("DELETE /api/watches/nvidia");
    expect(screen.getByRole("link", { name: /Manage API keys/ })).toHaveAttribute("href", "/keys");
  });

  it("deletes your account only after you type the confirmation", async () => {
    let body = "";
    server(account(), (url, init) => {
      if (url === "/api/account" && init?.method === "DELETE") {
        body = String(init.body);
        return new Response(null, { status: 204 });
      }
      return undefined;
    });
    const to = assign();
    await renderAt("/account");
    const button = await screen.findByRole("button", { name: "Delete my account" });
    expect(button).toBeDisabled();
    await userEvent.type(screen.getByLabelText(/to confirm/), "delete my account");
    await userEvent.click(button);
    await waitFor(() => expect(to).toEqual(["/"]));
    expect(JSON.parse(body)).toEqual({ confirm: "delete my account" });
  });

  it("offers Pro's monthly watch on a report, and watches for Pro", async () => {
    server(account());
    const { unmount } = render(<RouterProvider router={createMemoryRouter(routes, { initialEntries: [`/r/${sampleReport.slug}`] })} />);
    expect(await screen.findByRole("link", { name: /Watch monthly/ })).toHaveAttribute("href", "/pricing?plan=pro");
    unmount();

    const calls = server(account({ watches: 5 }), (url, init) =>
      url === `/api/watches/${sampleReport.slug}` && init?.method === "PUT"
        ? jsonResponse(200, { slug: sampleReport.slug, company: sampleReport.company, added_at: "", next_at: "", last_run_at: null })
        : undefined,
    );
    await renderAt(`/r/${sampleReport.slug}`);
    const watch = await screen.findByRole("button", { name: /Watch monthly/ });
    await waitFor(() => expect(watch).toBeEnabled());
    await userEvent.click(watch);
    expect(await screen.findByRole("button", { name: /Watching monthly/ })).toHaveAttribute("aria-pressed", "true");
    expect(calls).toContain(`PUT /api/watches/${sampleReport.slug}`);
  });

  it("points to Pro when this month's reports are used up", async () => {
    server(account(), (url, init) =>
      url === "/api/reports" && init?.method === "POST"
        ? jsonResponse(402, { detail: "You've used your 3 free reports this month.", plan: "starter" })
        : undefined,
    );
    await renderAt("/");
    await userEvent.type(await screen.findByLabelText("Company website"), "adyen.com{Enter}");
    const alert = await screen.findByText(/used your 3 free reports/);
    expect(within(alert).getByRole("link", { name: "See Pro" })).toHaveAttribute("href", "/pricing?plan=pro");
  });

  it("has terms and a privacy policy anyone can read", async () => {
    handler = () => jsonResponse(200, { required: true, granted: false, role: null, identity: null });
    await renderAt("/privacy");
    expect(await screen.findByRole("heading", { level: 1, name: "Privacy policy" })).toBeInTheDocument();
    expect(screen.getByText(/Argon2id hash/)).toBeInTheDocument();
    const terms = await renderAt("/terms");
    expect(await screen.findByRole("heading", { level: 1, name: "Terms of service" })).toBeInTheDocument();
    expect(terms.state.location.pathname).toBe("/terms");
  });
});

describe("Pricing", () => {
  const locked = () => {
    const sent: unknown[] = [];
    handler = (url, init) => {
      if (url === "/api/access") return jsonResponse(200, { required: true, granted: false });
      if (url === "/api/plan-requests" && init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as Record<string, string>;
        sent.push(body);
        return jsonResponse(201, { ...body, id: "p1", created_at: new Date().toISOString(), account: null, ip: "x" });
      }
      return jsonResponse(401, { detail: "Enter the access code to continue." });
    };
    return sent;
  };

  it("is public, compares the plans and switches to annual prices", async () => {
    locked();
    await renderAt("/pricing");
    expect(await screen.findByRole("heading", { level: 1, name: /Know where you stand/ })).toBeInTheDocument();
    expect(screen.queryByLabelText("Access code")).not.toBeInTheDocument();

    for (const name of ["Starter", "Pro", "Team", "Enterprise"]) {
      expect(screen.getByRole("heading", { level: 2, name })).toBeInTheDocument();
    }
    expect(screen.getByText("Most popular")).toBeInTheDocument();
    expect(screen.getByText("$29")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("radio", { name: /Annual/ }));
    expect(screen.getByText("$24")).toBeInTheDocument();
    expect(screen.getByText("$288 billed yearly")).toBeInTheDocument();

    const table = screen.getByRole("table", { name: "What each plan includes" });
    expect(within(table).getByRole("rowheader", { name: "New reports per month" })).toBeInTheDocument();
    expect(within(table).getAllByText("Included").length).toBeGreaterThan(10);
  });

  it("reserves a plan with the visitor's details", async () => {
    const sent = locked();
    const router = await renderAt("/pricing?billing=annual");
    await userEvent.click((await screen.findAllByRole("button", { name: "Choose Pro: Pro plan" }))[0]!);

    expect(router.state.location.search).toBe("?billing=annual&plan=pro");
    expect(screen.getByRole("heading", { level: 1, name: "Get Pro" })).toBeInTheDocument();
    expect(screen.getByText(/Nothing is charged now/)).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText("Work email"), "jane@acme.example");
    await userEvent.type(screen.getByLabelText(/Company/), "Acme");
    await userEvent.click(screen.getByRole("button", { name: "Reserve Pro" }));

    expect(await screen.findByRole("heading", { name: "Thanks, we'll be in touch" })).toBeInTheDocument();
    expect(screen.getByText("jane@acme.example")).toBeInTheDocument();
    expect(sent).toEqual([{ plan: "pro", billing: "annual", email: "jane@acme.example", company: "Acme" }]);
  });

  it("is linked from the landing page", async () => {
    locked();
    await renderAt("/");
    await screen.findByLabelText("Access code");
    expect(screen.getAllByRole("link", { name: /pricing/i })[0]).toHaveAttribute("href", "/pricing");
  });
});

describe("API docs and keys", () => {
  it("documents the API publicly, with examples in three languages", async () => {
    handler = (url) => (url === "/api/access" ? jsonResponse(200, { required: true, granted: false }) : jsonResponse(401, {}));
    await renderAt("/docs");
    expect(await screen.findByRole("heading", { level: 1, name: "Compete API" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Access code")).not.toBeInTheDocument();
    for (const title of ["List your reports", "Get a report", "Start a report", "Check a run", "Errors", "Limits"]) {
      expect(screen.getByRole("heading", { level: 2, name: title })).toBeInTheDocument();
    }
    expect(screen.getByText("/api/v1/jobs/{job_id}")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "OpenAPI spec (JSON)" })).toHaveAttribute("href", "/api/v1/openapi.json");

    const panel = screen.getByRole("tabpanel");
    expect(panel).toHaveTextContent("import os, time, requests");
    await userEvent.click(screen.getByRole("tab", { name: "curl" }));
    expect(screen.getByRole("tabpanel")).toHaveTextContent("curl -X POST");
  });

  it("lets a Google user make a key, shown once, and revoke it", async () => {
    let keys: Record<string, unknown>[] = [];
    handler = (url, init) => {
      if (url === "/api/access") {
        return jsonResponse(200, {
          required: true, granted: true, role: "visitor", google: true,
          identity: { kind: "google", name: "Jane Doe", email: "jane@acme.example" },
        });
      }
      if (url === "/api/keys" && init?.method === "POST") {
        const key = {
          id: "k1", name: "Dashboard", account: "google:1001", created_at: new Date().toISOString(), created_by: "self",
          hint: "cmp_live_Ab3x…", last_used_at: null, last_ip: null, requests: 0, reports_started: 0,
        };
        keys = [key];
        return jsonResponse(201, { ...key, secret: "cmp_live_Ab3xSECRET" });
      }
      if (url === "/api/keys") return jsonResponse(200, keys);
      if (url === "/api/keys/k1" && init?.method === "DELETE") {
        keys = [];
        return new Response(null, { status: 204 });
      }
      return url === "/api/reports" ? jsonResponse(200, sampleList) : jsonResponse(404, {});
    };
    vi.spyOn(window, "confirm").mockReturnValue(true);
    await renderAt("/keys");
    expect(await screen.findByText("No keys yet.")).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText("Key name"), "Dashboard");
    await userEvent.click(screen.getByRole("button", { name: "Make key" }));
    expect(await screen.findByText("cmp_live_Ab3xSECRET")).toBeInTheDocument();
    expect(screen.getByText(/only time it's shown/)).toBeInTheDocument();
    expect(screen.getByText("cmp_live_Ab3x…")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Revoke Dashboard" }));
    expect(await screen.findByText("No keys yet.")).toBeInTheDocument();
    expect(screen.queryByText("cmp_live_Ab3xSECRET")).not.toBeInTheDocument();
  });

  it("asks guests to sign in with Google for a key", async () => {
    handler = (url) =>
      url === "/api/access"
        ? jsonResponse(200, { required: true, granted: true, role: "visitor", google: true, identity: { kind: "guest", name: "Guest", email: "" } })
        : url === "/api/reports"
          ? jsonResponse(200, sampleList)
          : jsonResponse(403, {});
    await renderAt("/keys");
    expect(await screen.findByText(/API keys need an account of your own/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Make key" })).not.toBeInTheDocument();
  });
});
