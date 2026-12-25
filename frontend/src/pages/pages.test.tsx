import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { resetBriefing } from "../hooks/useBriefing";
import { resetMetaCache } from "../hooks/useMeta";
import { routes } from "../routes";
import { sampleList, sampleReport } from "../test/fixture";
import type { RivalReports } from "../api/types";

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
  resetBriefing();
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
  it("shows the release and model from /api/meta in the footer", async () => {
    handler = (url) =>
      url === "/api/meta" ? jsonResponse(200, { version: "v0.1.1-c88f300", model: "gpt-6-luna" }) : jsonResponse(200, sampleList);
    await renderAt("/");
    const chip = await within(screen.getByRole("contentinfo")).findByLabelText(
      "Release v0.1.1, commit c88f300. Reports written by gpt-6-luna",
    );
    expect(within(screen.getByRole("banner")).queryByLabelText(/^Release /)).not.toBeInTheDocument();
    expect(chip).toHaveTextContent("v0.1.1");
    expect(chip).toHaveTextContent("gpt-6-luna");
  });

  it.each([
    ["an admin", "admin", true],
    ["anyone else signed in", "visitor", false],
  ] as const)("shows the release and model to %s: %s", async (_who, role, visible) => {
    handler = (url) =>
      url === "/api/access"
        ? jsonResponse(200, { required: true, granted: true, role, identity: { kind: "google", name: "Jane Doe", email: "jane@acme.example" } })
        : url === "/api/meta"
          ? jsonResponse(200, { version: "v0.1.1-c88f300", model: "gpt-6-luna" })
          : jsonResponse(200, sampleList);
    await renderAt("/");
    await screen.findByRole("link", { name: /^Northwind Robotics/ });
    if (visible) expect(await screen.findByLabelText(/^Release v0.1.1/)).toHaveTextContent("gpt-6-luna");
    else {
      // /api/meta answered (asked for, and its answer rendered), without waiting on a clock
      await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([u]) => u === "/api/meta")).toBe(true));
      await act(async () => {});
      expect(screen.queryByLabelText(/^Release /)).not.toBeInTheDocument();
      expect(screen.queryByText("gpt-6-luna")).not.toBeInTheDocument();
    }
  });

  it("steps through light, dark and sunset, and remembers the choice", async () => {
    localStorage.setItem("theme", "light");
    await renderAt("/");
    const toggle = await screen.findByRole("button", { name: "Switch to dark theme" });
    expect(document.documentElement.dataset.theme).toBe("light");
    await userEvent.click(toggle);
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(localStorage.getItem("theme")).toBe("dark");
    await userEvent.click(screen.getByRole("button", { name: "Switch to sunset theme" }));
    expect(document.documentElement.dataset.theme).toBe("sunset");
    expect(localStorage.getItem("theme")).toBe("sunset");
    await userEvent.click(screen.getByRole("button", { name: "Switch to light theme" }));
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(localStorage.getItem("theme")).toBe("light");
    expect(screen.queryByRole("button", { name: /system/i })).not.toBeInTheDocument();
    localStorage.removeItem("theme");
    delete document.documentElement.dataset.theme;
  });

  it("starts in sunset, the default, before any choice", async () => {
    localStorage.removeItem("theme");
    delete document.documentElement.dataset.theme;
    await renderAt("/");
    await screen.findByRole("button", { name: "Switch to light theme" });
    expect(document.documentElement.dataset.theme).toBe("sunset");
    delete document.documentElement.dataset.theme;
  });

  it("keeps a saved sunset theme on the next visit", async () => {
    localStorage.setItem("theme", "sunset");
    await renderAt("/");
    await screen.findByRole("button", { name: "Switch to light theme" });
    expect(document.documentElement.dataset.theme).toBe("sunset");
    localStorage.removeItem("theme");
    delete document.documentElement.dataset.theme;
  });

  it("ends the header with a GitHub icon linking to the source, when the build names the repo", async () => {
    vi.stubEnv("VITE_REPO_URL", "https://github.com/example/compete");
    onTestFinished(() => {
      vi.unstubAllEnvs();
    });
    handler = (url) =>
      url === "/api/access"
        ? jsonResponse(200, { required: true, granted: true, role: "visitor", identity: { kind: "email", name: "Jane", email: "jane@acme.example" } })
        : jsonResponse(200, sampleList);
    await renderAt("/");
    const source = await screen.findByRole("link", { name: "Source on GitHub" });
    expect(source).toHaveAttribute("href", "https://github.com/example/compete");
    expect(within(screen.getByRole("navigation", { name: "Main" })).queryByRole("link", { name: /GitHub/ })).not.toBeInTheDocument();
    const theme = screen.getByRole("button", { name: /^Switch to/ });
    // all the way to the right, inside a wrapper that keeps it off a phone's header (the footer has it)
    const group = source.parentElement!.parentElement!;
    expect(source.parentElement).toHaveClass("hidden", "sm:contents");
    expect(group).toBe(theme.parentElement);
    expect(group.lastElementChild).toBe(source.parentElement);
    delete document.documentElement.dataset.theme;
  });

  it("ends the public pages' header with the GitHub icon too", async () => {
    vi.stubEnv("VITE_REPO_URL", "https://github.com/example/compete");
    onTestFinished(() => {
      vi.unstubAllEnvs();
    });
    await renderAt("/pricing");
    const header = await screen.findByRole("banner");
    const source = await within(header).findByRole("link", { name: "Source on GitHub" });
    expect(source).toHaveAttribute("href", "https://github.com/example/compete");
    // last in the header (inside a wrapper that keeps it off a phone's header, where the footer has it)
    const group = source.parentElement!.parentElement!;
    expect(group.lastElementChild).toBe(source.parentElement);
    expect(group).toContainElement(within(header).getByRole("button", { name: /^Switch to/ }));
    delete document.documentElement.dataset.theme;
  });

  it("links to Reports in the header when signed in, and only then", async () => {
    handler = (url) =>
      url === "/api/access"
        ? jsonResponse(200, { required: true, granted: true, role: "visitor", identity: { kind: "email", name: "Jane", email: "jane@acme.example" } })
        : jsonResponse(200, sampleList);
    const scrolled = vi.fn();
    Element.prototype.scrollIntoView = scrolled;
    onTestFinished(() => {
      delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
    });
    const router = await renderAt("/");
    const main = await screen.findByRole("navigation", { name: "Main" });
    const link = await within(main).findByRole("link", { name: "Reports" });
    expect(link).toHaveAttribute("href", "/#my-reports");
    await userEvent.click(link);
    expect(router.state.location.hash).toBe("#my-reports");
    expect(await screen.findByRole("region", { name: "My Reports" })).toHaveAttribute("id", "my-reports");
    await waitFor(() => expect(scrolled).toHaveBeenCalled()); // to the list
    cleanup();

    handler = (url) => (url === "/api/access" ? jsonResponse(200, { required: false, granted: true }) : jsonResponse(200, sampleList));
    await renderAt("/");
    const open = await screen.findByRole("navigation", { name: "Main" });
    await screen.findByRole("heading", { name: "Recently Generated" });
    expect(within(open).queryByRole("link", { name: "Reports" })).not.toBeInTheDocument(); // no accounts: no "my"
  });

  it("keeps API on the left (Pricing is behind Upgrade when signed in), and the account, sign-out and the theme together on the right", async () => {
    handler = (url) =>
      url === "/api/access"
        ? jsonResponse(200, { required: true, granted: true, role: "admin", identity: { kind: "google", name: "Jane Doe", email: "jane@acme.example" } })
        : jsonResponse(200, sampleList);
    await renderAt("/");
    const main = await screen.findByRole("navigation", { name: "Main" });
    expect(within(main).getByRole("link", { name: "API" })).toBeInTheDocument();
    expect(within(main).queryByRole("link", { name: "Pricing" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reports" })).not.toBeInTheDocument();
    const right = [
      screen.getByTitle("Signed in with Google as Jane Doe (jane@acme.example)"),
      screen.getByRole("button", { name: "Sign out" }),
      screen.getByRole("button", { name: /Switch to/ }),
    ];
    for (const el of right) {
      expect(main).not.toContainElement(el);
      expect(el.parentElement).toBe(right[2]!.parentElement);
    }
    delete document.documentElement.dataset.theme;
  });

  it("hides the chip when /api/meta is unavailable", async () => {
    await renderAt("/");
    await screen.findByRole("link", { name: /^Northwind Robotics/ });
    expect(screen.queryByLabelText(/^Release /)).not.toBeInTheDocument();
  });
});

describe("HomePage", () => {
  it("lists featured reports", async () => {
    await renderAt("/");
    expect(await screen.findByRole("link", { name: /^Northwind Robotics/ })).toHaveAttribute("href", "/r/northwind-robotics");
  });

  it("shows each company's icon, or its initials when there's none", async () => {
    await renderAt("/");
    const card = await screen.findByRole("link", { name: /^Northwind Robotics/ });
    const icon = card.querySelector("img")!;
    expect(icon).toHaveAttribute("src", "/api/favicon/northwindrobotics.example");
    fireEvent.error(icon); // no icon for this website
    expect(card.querySelector("img")).toBeNull();
    expect(card).toHaveTextContent(/^NR/);
    // A company with no website on record shows its initials straight away.
    const other = screen.getByRole("link", { name: /^Contoso Automation/ });
    expect(other.querySelector("img")).toBeNull();
  });

  it("goes straight to a cached report", async () => {
    handler = (_url, init) =>
      init?.method === "POST" ? jsonResponse(200, { status: "ready", slug: "northwind-robotics" }) : jsonResponse(200, sampleList);
    const router = await renderAt("/");
    await userEvent.type(screen.getByLabelText("Company name or website"), "northwind.example{enter}");
    await waitFor(() => expect(router.state.location.pathname).toBe("/r/northwind-robotics"));
  });

  it("follows a queued job", async () => {
    handler = (_url, init) =>
      init?.method === "POST" ? jsonResponse(202, { status: "queued", job_id: "j1" }) : jsonResponse(200, sampleList);
    const router = await renderAt("/");
    await userEvent.type(screen.getByLabelText("Company name or website"), "acme.com{enter}");
    await waitFor(() => expect(router.state.location.pathname).toBe("/jobs/j1"));
  });

  it("says it's finding the competitors before they pop up, and can be closed", async () => {
    const choices = {
      website: "nvidia.com", company: "NVIDIA", sector: "Semiconductors", max: 4, existing: null,
      candidates: [{ name: "AMD", website: "amd.com", why: "Makes chips." }], suggested: ["AMD"],
    };
    let release: () => void = () => undefined;
    handler = (url) => {
      if (url === "/api/competitors/discover")
        return new Promise<Response>((done) => {
          release = () => done(jsonResponse(200, choices));
        }) as unknown as Response;
      return jsonResponse(200, sampleList);
    };
    await renderAt("/");
    await userEvent.type(screen.getByLabelText("Company name or website"), "nvidia.com{enter}");
    const finding = await screen.findByRole("dialog", { name: "Finding nvidia.com's competitors" });
    expect(within(finding).getByRole("progressbar")).toBeInTheDocument();
    expect(within(finding).getByText(/takes a few seconds/)).toBeInTheDocument();
    release();
    expect(await screen.findByRole("dialog", { name: "Who should we compare NVIDIA with?" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: /Finding/ })).not.toBeInTheDocument();
    cleanup();

    // closed while it's finding them: nothing pops up afterwards
    await renderAt("/");
    await userEvent.type(screen.getByLabelText("Company name or website"), "nvidia.com{enter}");
    await screen.findByRole("dialog", { name: "Finding nvidia.com's competitors" });
    await userEvent.keyboard("{Escape}");
    await act(async () => {
      release(); // the answer lands after the dialog closed
      await Promise.resolve();
    });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("finds the competitors to choose from, and sends the ones chosen with the website", async () => {
    const posted: unknown[] = [];
    const choices = {
      website: "nvidia.com", company: "NVIDIA", sector: "Semiconductors", max: 4, existing: "nvidia",
      candidates: ["AMD", "Intel", "Qualcomm", "Broadcom", "Arm"].map((name) => ({ name, website: `${name.toLowerCase()}.com`, why: `${name} makes chips.` })),
      suggested: ["AMD", "Intel", "Qualcomm", "Broadcom"],
    };
    handler = (url, init) => {
      if (url === "/api/competitors/discover") return jsonResponse(200, choices);
      if (init?.method === "POST") {
        posted.push(JSON.parse(String(init.body)));
        return jsonResponse(202, { status: "queued", job_id: "j1" });
      }
      return jsonResponse(200, sampleList);
    };
    const router = await renderAt("/");
    await userEvent.type(screen.getByLabelText("Company name or website"), "nvidia.com{enter}");
    const chooser = await screen.findByRole("dialog", { name: "Who should we compare NVIDIA with?" });
    // the suggestion (the current report's) is ticked; keeping it would open that report
    expect(within(chooser).getByRole("checkbox", { name: /AMD/ })).toBeChecked();
    expect(within(chooser).getByRole("checkbox", { name: /Arm/ })).toBeDisabled(); // 4 of 4 already
    expect(within(chooser).getByRole("button", { name: /Open the report/ })).toBeInTheDocument();
    await userEvent.click(within(chooser).getByRole("checkbox", { name: /Broadcom/ }));
    await userEvent.click(within(chooser).getByRole("checkbox", { name: /Arm/ }));
    await userEvent.type(within(chooser).getByLabelText("Missing one?"), "Cerebras{enter}"); // a fifth: listed, not ticked
    expect(within(chooser).getByRole("checkbox", { name: /Cerebras/ })).not.toBeChecked();
    expect(within(chooser).getByText(/A comparison of your own/)).toBeInTheDocument();
    await userEvent.click(within(chooser).getByRole("button", { name: /Start report/ }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/jobs/j1"));
    expect(posted).toEqual([
      { website: "nvidia.com", competitors: ["AMD (amd.com)", "Intel (intel.com)", "Qualcomm (qualcomm.com)", "Arm (arm.com)"], refresh: false },
    ]);
  });

  it("says why when the website isn't a company's, and offers Starter's limit and Pro", async () => {
    handler = (url) =>
      url === "/api/competitors/discover"
        ? jsonResponse(422, { detail: "asdf.com doesn't look like a company's own website." })
        : jsonResponse(200, sampleList);
    await renderAt("/");
    await userEvent.type(screen.getByLabelText("Company name or website"), "asdf.com{enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("asdf.com doesn't look like a company's own website.");
    cleanup();
    const choices = {
      website: "nvidia.com", company: "NVIDIA", sector: "Semiconductors", max: 2, existing: null,
      candidates: ["AMD", "Intel", "Qualcomm"].map((name) => ({ name, website: null, why: "Chips." })),
      suggested: ["AMD", "Intel"],
    };
    handler = (url) => (url === "/api/competitors/discover" ? jsonResponse(200, choices) : jsonResponse(200, sampleList));
    await renderAt("/");
    await userEvent.type(screen.getByLabelText("Company name or website"), "nvidia.com{enter}");
    const chooser = await screen.findByRole("dialog", { name: "Who should we compare NVIDIA with?" });
    expect(within(chooser).getByText("2 of 2 chosen")).toBeInTheDocument();
    expect(within(chooser).getByRole("link", { name: "Pro compares up to 4" })).toHaveAttribute("href", "/pricing?plan=pro");
  });

  it("asks for the company's website, and sends what was typed", async () => {
    const posted: unknown[] = [];
    const searched: string[] = [];
    handler = (url, init) => {
      if (url === "/api/competitors/discover") return jsonResponse(404, { detail: "Not found." });
      if (init?.method === "POST") {
        posted.push(JSON.parse(String(init.body)));
        return jsonResponse(202, { status: "queued", job_id: "j1" });
      }
      if (url.startsWith("/api/company-search")) {
        searched.push(url);
        return url.includes("nvidia")
          ? jsonResponse(200, [
              { name: "Nvidia", description: "American multinational technology company", website: "nvidia.com" },
              { name: "CUDA", description: "parallel computing platform", website: "developer.nvidia.com" },
            ])
          : jsonResponse(200, []);
      }
      return jsonResponse(200, sampleList);
    };
    const router = await renderAt("/");
    const field = screen.getByLabelText("Company name or website");
    expect(field).toHaveAttribute("placeholder", "Company name or website, e.g. NVIDIA or nvidia.com");

    // A name finds nothing: say so, and suggest the website.
    await userEvent.type(field, "Zzyzx Holdings{enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("No company called “Zzyzx Holdings” was found.");
    expect(posted).toEqual([]);

    // A name is looked up, and the matches are offered with their websites; nothing starts until one is picked.
    await userEvent.clear(field);
    await userEvent.type(field, "nvidia{enter}");
    const group = await screen.findByRole("dialog", { name: "Which company do you mean?" });
    expect(searched.at(-1)).toBe("/api/company-search?q=nvidia");
    expect(within(within(group).getByRole("list")).getAllByRole("button")).toHaveLength(2); // plus Close
    expect(posted).toEqual([]);
    await userEvent.click(within(group).getByRole("button", { name: "Nvidia, American multinational technology company (nvidia.com)" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/jobs/j1"));
    expect(posted).toEqual([{ website: "nvidia.com", refresh: false }]); // made from the company's own website
  });

  it("starts a report from a website (the AI choosing when there is no list), after closing the matches", async () => {
    const posted: unknown[] = [];
    handler = (url, init) => {
      if (url === "/api/competitors/discover") return jsonResponse(404, { detail: "Not found." });
      if (init?.method === "POST") {
        posted.push(JSON.parse(String(init.body)));
        return jsonResponse(202, { status: "queued", job_id: "j1" });
      }
      if (url.startsWith("/api/company-search")) {
        return jsonResponse(200, [{ name: "Nvidia", description: null, website: "nvidia.com" }]);
      }
      return jsonResponse(200, sampleList);
    };
    const router = await renderAt("/");
    const field = screen.getByLabelText("Company name or website");
    await userEvent.type(field, "nvidia{enter}");
    await screen.findByRole("dialog", { name: "Which company do you mean?" });
    await userEvent.keyboard("{Escape}"); // the popup closes; the website is typed instead
    expect(screen.queryByRole("dialog", { name: "Which company do you mean?" })).not.toBeInTheDocument();
    expect(field).toHaveFocus(); // back where they were
    await userEvent.clear(field);
    await userEvent.type(field, "https://www.nvidia.com/en-us/{enter}");
    await waitFor(() => expect(router.state.location.pathname).toBe("/jobs/j1"));
    expect(posted).toEqual([{ website: "https://www.nvidia.com/en-us/", refresh: false }]);
  });

  it("asks for the website when a name can't be looked up", async () => {
    handler = (url) =>
      url.startsWith("/api/company-search")
        ? jsonResponse(503, { detail: "Couldn't search for companies right now." })
        : jsonResponse(200, sampleList);
    await renderAt("/");
    await userEvent.type(screen.getByLabelText("Company name or website"), "Acme{enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Couldn't look that name up. Enter the company's website instead, like nvidia.com.",
    );
  });

  it("explains rate limits with the retry time", async () => {
    handler = (url, init) =>
      url === "/api/competitors/discover"
        ? jsonResponse(404, { detail: "Not found." }) // no list to choose from: the AI chooses
        : init?.method === "POST"
        ? jsonResponse(429, { detail: "You can generate 3 new reports per hour." }, { "Retry-After": "600" })
        : jsonResponse(200, sampleList);
    await renderAt("/");
    await userEvent.type(screen.getByLabelText("Company name or website"), "acme.com{enter}");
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

  it("shows a row per researcher agent, and no separate review step", async () => {
    await renderAt("/jobs/j4");
    const source = await eventSource();
    source.emit("progress", { step: "plan", status: "completed", message: "Acme · Robots", data: { company: "Acme", sector: "Robots", competitors: ["Contoso"] } });
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual(["Plan", "Research", "Score", "Draft", "Fact-Check"]);
    source.emit("progress", { step: "research", status: "started", message: "2 researchers working in parallel", data: { agents: ["Acme", "Contoso"], total: 10, round: 1 } });
    source.emit("progress", { step: "research", status: "progress", message: "Contoso pricing 2026", data: { agent: "Contoso", completed: 1, total: 10, results: 5 } });
    source.emit("progress", { step: "research", status: "progress", message: "Acme: done · 6 searches, 28 pages", data: { agent: "Acme", finished: true, searches: 6, sources: 28, failed: false } });

    const rows = within(screen.getByRole("list", { name: "Researchers" })).getAllByRole("listitem");
    expect(rows[0]).toHaveTextContent("Acme6 searches · 28 pagesFinished");
    expect(rows[1]).toHaveTextContent("Contoso1 searchContoso pricing 2026");
    expect(screen.getByRole("progressbar", { name: "Searches completed" })).toHaveAttribute("aria-valuenow", "1");
    expect(screen.queryByRole("heading", { name: "Review" })).not.toBeInTheDocument();

    // each company scored on its own, then compared: the step between research and the draft
    source.emit("progress", { step: "score", status: "started", message: "Scoring 2 companies on a shared scale", data: {} });
    source.emit("progress", { step: "score", status: "progress", message: "Comparing all 2 companies side by side", data: {} });
    const scoring = screen.getByRole("heading", { name: "Score" }).closest("li")!;
    expect(scoring).toHaveAttribute("aria-current", "step");
    expect(scoring).toHaveTextContent("Comparing all 2 companies side by side");
  });

  it("shows the review step on a run of the older pipeline", async () => {
    await renderAt("/jobs/j5");
    const source = await eventSource();
    source.emit("progress", { step: "research", status: "completed", message: "27 sources collected", data: { sources: 27, round: 1 } });
    source.emit("progress", { step: "review", status: "started", message: "Checking the evidence for gaps", data: {} });
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual([
      "Plan",
      "Research",
      "Review",
      "Draft",
      "Fact-Check",
    ]);
  });

  it("tells the account that asked that the PDF will be emailed", async () => {
    const access = (identity: unknown, report_emails = true) => (url: string) =>
      url === "/api/access"
        ? jsonResponse(200, { required: true, granted: true, role: "visitor", google: true, email: true, report_emails, identity })
        : jsonResponse(404, {});
    for (const [identity, emails, shown] of [
      [{ kind: "google", name: "Jane Doe", email: "jane@acme.example" }, true, true],
      [{ kind: "email", name: "Sam Lee", email: "sam@acme.example" }, true, true],
      [null, true, false], // an open app: no account to email
      [{ kind: "google", name: "Jane Doe", email: "jane@acme.example" }, false, false],
    ] as const) {
      handler = access(identity, emails);
      const { unmount } = render(<RouterProvider router={createMemoryRouter(routes, { initialEntries: ["/jobs/j9"] })} />);
      await eventSource();
      await screen.findByRole("heading", { level: 1 });
      const note = screen.queryByText(/we'll also email the PDF to/);
      if (shown) expect(note).toHaveTextContent(`we'll also email the PDF to ${identity!.email}`);
      else expect(note).not.toBeInTheDocument();
      unmount();
      FakeEventSource.instances.length = 0;
    }
  });

  it("opens a report that finished while the progress stream was lost", async () => {
    const base = handler;
    handler = (url, init) => (url === "/api/jobs/j6" ? jsonResponse(200, { status: "done", slug: "nvidia" }) : base(url, init));
    const router = await renderAt("/jobs/j6");
    const source = await eventSource();
    source.readyState = 2; // EventSource gave up
    act(() => source.onerror?.());
    await waitFor(() => expect(router.state.location.pathname).toBe("/r/nvidia"));
  });

  it("shows a job's real failure when the stream closes, not a lost connection", async () => {
    const base = handler;
    handler = (url, init) =>
      url === "/api/jobs/j7" ? jsonResponse(200, { status: "failed", error: "The AI provider refused." }) : base(url, init);
    await renderAt("/jobs/j7");
    const source = await eventSource();
    source.readyState = 2;
    act(() => source.onerror?.());
    expect(await screen.findByText("The AI provider refused.")).toBeInTheDocument();
    expect(screen.queryByText(/Lost the connection/)).not.toBeInTheDocument();
  });

  it("starts a new job's progress from nothing, and ignores the old job's events", async () => {
    const router = await renderAt("/jobs/j8");
    const first = await eventSource();
    first.emit("progress", { step: "plan", status: "completed", message: "Tesla · Cars", data: { company: "Tesla", sector: "Cars", competitors: ["BYD"] } });
    await waitFor(() => expect(document.title).toMatch(/Tesla/));
    await act(() => router.navigate("/jobs/j10"));
    await waitFor(() => expect(FakeEventSource.instances.length).toBe(2));
    expect(first.closed).toBe(true);
    first.emit("failed", { kind: "internal", message: "From the old job." });
    expect(screen.queryByText("From the old job.")).not.toBeInTheDocument();
    expect(document.title).not.toMatch(/Tesla/);
  });

  it("explains a failure and offers a new search", async () => {
    await renderAt("/jobs/j2");
    (await eventSource()).emit("failed", { kind: "invalid_company", message: "'asdf' isn't a company." });
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("We Couldn't Find That Company");
    expect(screen.getByText("'asdf' isn't a company.")).toBeInTheDocument();
    expect(screen.getByLabelText("Company name or website")).toBeInTheDocument();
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
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("A Service the Report Depends on Failed");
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
  it("says whose research ran out of time, and nothing when every researcher finished", async () => {
    const cut = { ...sampleReport, stats: { ...sampleReport.stats, pipeline: "v2" as const, cut_short: ["Gyu-Kaku", "Kobe"] } };
    handler = (url) => (url.startsWith("/api/company-facts/") ? jsonResponse(404, { detail: "No facts." }) : jsonResponse(200, cut));
    await renderAt("/r/northwind-robotics");
    expect(
      await screen.findByText("The research on Gyu-Kaku and Kobe ran out of time and was stopped, so the evidence on them is thinner than on the rest."),
    ).toBeInTheDocument();
    cleanup();

    handler = (url) =>
      url.startsWith("/api/company-facts/") ? jsonResponse(404, { detail: "No facts." }) : jsonResponse(200, sampleReport);
    await renderAt("/r/northwind-robotics");
    await screen.findByText(sampleReport.executive_summary);
    expect(screen.queryByText(/ran out of time/)).not.toBeInTheDocument();
  });

  it("shows the company at a glance above the summary, from Wikidata and Wikipedia, or nothing", async () => {
    const facts = {
      name: "Northwind Robotics", description: "robotics company", ceo: ["Ada Park"], founded: "2011-03-09",
      founders: ["Ada Park", "Lee Chen"], headquarters: "Oslo, Norway", employees: 4200, employees_as_of: "2026-01",
      industry: ["robotics"], listings: [{ exchange: "Oslo Børs", ticker: "NWR" }],
      market_cap: { amount: 3634000000000, currency: "USD", as_of: "2026-11-29" },
      revenue: { amount: 11260037000000, currency: "JPY", as_of: "2024" }, parent: null,
      wikidata_url: "https://www.wikidata.org/wiki/Q1", wikipedia_url: "https://en.wikipedia.org/wiki/Northwind",
      extract: "Northwind Robotics is a fictional robotics company.", fetched_at: "2026-12-01T00:00:00Z",
    };
    const asked: string[] = [];
    handler = (url) => {
      if (url.startsWith("/api/company-facts/")) {
        asked.push(url);
        return jsonResponse(200, facts);
      }
      return jsonResponse(200, sampleReport);
    };
    await renderAt("/r/northwind-robotics");
    const card = await screen.findByRole("region", { name: /Northwind Robotics/ });
    expect(asked).toEqual([`/api/company-facts/northwindrobotics.example?name=${encodeURIComponent(sampleReport.company)}`]);
    expect(within(card).getByText("Ada Park")).toBeInTheDocument(); // CEO
    expect(within(card).getByText("9 March 2011")).toBeInTheDocument();
    expect(within(card).getByText("by Ada Park, Lee Chen")).toBeInTheDocument();
    expect(within(card).getByText("Oslo Børs: NWR")).toBeInTheDocument();
    expect(within(card).getByText("$3.63 trillion")).toBeInTheDocument();
    expect(within(card).getByText("as of 29 November 2026")).toBeInTheDocument();
    expect(within(card).getByText("¥11.3 trillion")).toBeInTheDocument();
    expect(within(card).getByText("for 2024")).toBeInTheDocument();
    expect(within(card).getByText("4,200")).toBeInTheDocument();
    expect(within(card).getByText(facts.extract)).toBeInTheDocument();
    expect(within(card).getByRole("link", { name: /Read more on Wikipedia/ })).toHaveAttribute("href", facts.wikipedia_url);
    // above the executive summary
    const summary = screen.getByText(sampleReport.executive_summary);
    expect(card.compareDocumentPosition(summary) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    cleanup();

    handler = (url) =>
      url.startsWith("/api/company-facts/") ? jsonResponse(404, { detail: "No facts." }) : jsonResponse(200, sampleReport);
    await renderAt("/r/northwind-robotics");
    await screen.findByText(sampleReport.executive_summary);
    await waitFor(() => expect(document.querySelector('[aria-hidden].animate-pulse.h-40')).toBeNull());
    expect(screen.queryByRole("region", { name: /Northwind Robotics/ })).not.toBeInTheDocument();
  });

  it("says what the fact-check found, and nothing on a report made before it", async () => {
    handler = () => jsonResponse(200, sampleReport);
    await renderAt("/r/northwind-robotics");
    expect(
      await screen.findByText(
        "Fact-checked: 38 of 41 cited claims were backed by their sources as written; 2 were corrected and 1 removed.",
      ),
    ).toBeInTheDocument();
    cleanup();

    handler = () => jsonResponse(200, { ...sampleReport, stats: { ...sampleReport.stats, verification: undefined } });
    await renderAt("/r/northwind-robotics");
    await screen.findByRole("heading", { level: 1, name: sampleReport.company });
    expect(screen.queryByText(/^Fact-checked/)).not.toBeInTheDocument();
  });

  it("answers questions about the report from its own sources", async () => {
    const asked: unknown[] = [];
    handler = (url, init) => {
      if (url === `/api/reports/${sampleReport.slug}/ask`) {
        asked.push(JSON.parse(String(init?.body)));
        return jsonResponse(200, {
          sentences: [{ text: "Northwind leads on software.", source_ids: [1] }],
          unanswerable: false, removed: 1, remaining: 9,
        });
      }
      return url === `/api/reports/${sampleReport.slug}` ? jsonResponse(200, sampleReport) : jsonResponse(200, sampleList);
    };
    // Newer browsers return a Promise from scrollIntoView; an effect returning it crashed the page.
    const scroll = Object.getOwnPropertyDescriptor(Element.prototype, "scrollIntoView");
    Element.prototype.scrollIntoView = vi.fn(() => Promise.resolve()) as unknown as Element["scrollIntoView"];
    onTestFinished(() => {
      if (scroll) Object.defineProperty(Element.prototype, "scrollIntoView", scroll);
      else delete (Element.prototype as Partial<Element>).scrollIntoView;
    });
    await renderAt("/r/northwind-robotics");
    // Two buttons, one panel: in the sidebar (above Save as PDF) and first under the headline,
    // where the PDF is in Downloads, with Excel and the board deck.
    const asks = await screen.findAllByRole("button", { name: "Ask about this report" });
    expect(asks).toHaveLength(2);
    const sidebar = asks.find((a) => within(a.parentElement!).queryByRole("button", { name: /Save as PDF/ }));
    const header = asks.find((a) => a !== sidebar);
    const pdf = within(sidebar!.parentElement!).getByRole("button", { name: /Save as PDF/ });
    expect(sidebar!.compareDocumentPosition(pdf) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const downloads = screen.getByRole("region", { name: "Downloads" });
    expect(within(downloads).getByRole("button", { name: /Save as PDF/ })).toBeInTheDocument();
    expect(within(downloads).getByRole("link", { name: /^Excel$/ })).toBeInTheDocument();
    expect(header!.compareDocumentPosition(downloads) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await userEvent.click(sidebar!);
    const panel = screen.getByRole("dialog", { name: "Ask about this report" });
    const suggestion = within(panel).getAllByRole("button").find((b) => b.textContent?.startsWith("What gives"))!;
    await userEvent.click(suggestion);
    expect(await within(panel).findByText("Northwind leads on software.")).toBeInTheDocument();
    expect(within(panel).getByText("1 sentence was left out because it could not be verified.")).toBeInTheDocument();
    expect(within(panel).getByText("This answer has not been fact-checked.")).toBeInTheDocument();
    expect(within(panel).getByText("9 questions left this month.")).toBeInTheDocument();
    expect(asked).toEqual([{ question: suggestion.textContent, history: [] }]);

    await userEvent.type(within(panel).getByLabelText("Your question"), "And pricing?{enter}");
    await waitFor(() => expect(asked).toHaveLength(2));
    expect((asked[1] as { history: unknown[] }).history).toEqual([
      { question: suggestion.textContent, answer: "Northwind leads on software." },
    ]);
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Ask about this report" })).not.toBeInTheDocument();
    // the other button opens the same conversation
    await userEvent.click(header!);
    expect(screen.getAllByRole("dialog", { name: "Ask about this report" })).toHaveLength(1);
    expect(within(screen.getByRole("dialog")).getAllByText("Northwind leads on software.").length).toBeGreaterThan(0);
  });

  it("links each rival's battlecard, which shows the card or the upgrade", async () => {
    const rival = sampleReport.companies.find((c) => !c.is_target)!;
    const card = {
      report_slug: sampleReport.slug, company: sampleReport.company, rival: rival.name, rival_website: null,
      generated_at: "2026-12-01T00:00:00Z", summary: "We win on software.",
      why_we_win: [{ text: "Better fleet software", source_ids: [1] }], why_they_win: [{ text: "Cheaper", source_ids: [2] }],
      pricing: [], recent_moves: [], landmines: [{ text: "Ask about mixed fleets", source_ids: [1] }],
      objections: [{ objection: "They're cheaper", response: "Lower total cost with us", source_ids: [1] }],
      checked: 4, removed: 1, sources: sampleReport.sources.slice(0, 2),
    };
    let allowed = true;
    handler = (url) => {
      if (url.startsWith(`/api/reports/${sampleReport.slug}/battlecards/`)) {
        return allowed ? jsonResponse(200, card) : jsonResponse(403, { detail: "Battlecards are part of the Pro plan." });
      }
      return url === `/api/reports/${sampleReport.slug}` ? jsonResponse(200, sampleReport) : jsonResponse(200, sampleList);
    };
    const router = await renderAt("/r/northwind-robotics");
    const links = await screen.findAllByRole("link", { name: "Battlecard" });
    await userEvent.click(links[0]!);
    await waitFor(() => expect(router.state.location.pathname).toMatch(/^\/r\/northwind-robotics\/battlecard\//));
    expect(await screen.findByRole("heading", { level: 1, name: `${sampleReport.company} vs ${rival.name}` })).toBeInTheDocument();
    expect(screen.getByText("Better fleet software")).toBeInTheDocument();
    expect(screen.getByText("“They're cheaper”")).toBeInTheDocument();
    expect(screen.getByText(/Fact-checked: 4 cited points checked against their sources; 1 left out/)).toBeInTheDocument();
    cleanup();

    allowed = false;
    await renderAt(`/r/northwind-robotics/battlecard/x`);
    expect(await screen.findByText("Battlecards Are a Pro Feature")).toBeInTheDocument();
    cleanup();

    // a free (Starter) copy: the button is greyed out with "Get Pro", and leads to pricing
    const free = { ...sampleReport, locked: { plan: "pro" as const, rivals: 0, risks: 0, recommendations: 0 } };
    handler = (url) => (url === `/api/reports/${sampleReport.slug}` ? jsonResponse(200, free) : jsonResponse(200, sampleList));
    await renderAt("/r/northwind-robotics");
    const locked = await screen.findAllByRole("link", { name: /^Battlecard against .+: a Pro feature\. Get Pro$/ });
    expect(locked[0]).toHaveAttribute("href", "/pricing?plan=pro");
    expect(screen.queryByRole("link", { name: "Battlecard" })).not.toBeInTheDocument();
  });

  it("makes a public share link, and can stop sharing it", async () => {
    const calls: string[] = [];
    handler = (url, init) => {
      calls.push(`${init?.method ?? "GET"} ${url}`);
      if (url === `/api/reports/${sampleReport.slug}/share`) return jsonResponse(200, { token: "tok123", url: "/s/tok123" });
      if (url === "/api/shares/tok123") return new Response(null, { status: 204 });
      return url === `/api/reports/${sampleReport.slug}` ? jsonResponse(200, sampleReport) : jsonResponse(200, sampleList);
    };
    await renderAt("/r/northwind-robotics");
    await userEvent.click(await screen.findByRole("button", { name: "Share link" }));
    expect(await screen.findByLabelText("Share link")).toHaveValue(`${window.location.origin}/s/tok123`);
    expect(screen.getByRole("status")).toHaveTextContent("Anyone with it can read this report, without an account.");
    await userEvent.click(screen.getByRole("button", { name: "Stop sharing" }));
    await waitFor(() => expect(calls).toContain("DELETE /api/shares/tok123"));
    expect(await screen.findByRole("button", { name: "Share link" })).toBeInTheDocument();
  });

  it("opens a shared link without an account, read-only", async () => {
    const free = { ...sampleReport, risks: [], recommendations: [], locked: { plan: "pro" as const, rivals: 1, risks: 3, recommendations: 4 } };
    handler = (url) => {
      if (url === "/api/shared/tok123") return jsonResponse(200, free);
      if (url === "/api/shared/gone") return jsonResponse(404, { detail: "This shared link doesn't work any more." });
      if (url === "/api/access") return jsonResponse(200, { required: true, granted: false, role: null, google: true, email: true, identity: null });
      return jsonResponse(401, { detail: "Sign in to continue." });
    };
    await renderAt("/s/tok123");
    expect(await screen.findByRole("heading", { level: 1, name: sampleReport.company })).toBeInTheDocument();
    expect(screen.getByText("Shared with you")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Make your own, free" })).toHaveAttribute("href", "/signup");
    expect(screen.getAllByRole("button", { name: /Save as PDF|PDF/ }).length).toBeGreaterThan(0);
    for (const action of ["Share link", "Copy link", "Change competitors", /Regenerate/, /Watch/]) {
      expect(screen.queryByRole("button", { name: action })).not.toBeInTheDocument();
    }
    expect(screen.getByText("Risks Are a Pro Feature")).toBeInTheDocument(); // a free account's link: the free copy
    cleanup();

    await renderAt("/s/gone");
    expect(await screen.findByRole("heading", { level: 1, name: "This Link Doesn't Work" })).toBeInTheDocument();
    expect(screen.getByText("This shared link doesn't work any more.")).toBeInTheDocument();
  });

  it("never shows one shared report beside another link's download", async () => {
    let release: (r: Response) => void = () => {};
    handler = (url) => {
      if (url === "/api/shared/first") return jsonResponse(200, sampleReport);
      if (url === "/api/shared/second") return new Promise<Response>((resolve) => (release = resolve)) as unknown as Response;
      if (url === "/api/access") return jsonResponse(200, { required: true, granted: false, role: null, google: true, email: true, identity: null });
      return jsonResponse(401, { detail: "Sign in to continue." });
    };
    const router = await renderAt("/s/first");
    expect(await screen.findByRole("heading", { level: 1, name: sampleReport.company })).toBeInTheDocument();
    await act(() => router.navigate("/s/second"));
    // the second link is still loading: the first report is gone, not paired with its PDF button
    await waitFor(() => expect(screen.queryByRole("heading", { level: 1, name: sampleReport.company })).not.toBeInTheDocument());
    release(jsonResponse(200, { ...sampleReport, company: "Second Co" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Second Co" })).toBeInTheDocument();
  });

  it("runs the report again against competitors you choose", async () => {
    const posted: unknown[] = [];
    handler = (url, init) => {
      if (init?.method === "POST") {
        posted.push(JSON.parse(String(init.body)));
        return jsonResponse(202, { status: "queued", job_id: "j9" });
      }
      return url === `/api/reports/${sampleReport.slug}` ? jsonResponse(200, sampleReport) : jsonResponse(200, sampleList);
    };
    const router = await renderAt("/r/northwind-robotics");
    await userEvent.click(await screen.findByRole("button", { name: "Change competitors" }));
    const rivals = sampleReport.companies.filter((c) => !c.is_target).map((c) => c.name);
    const chosen = screen.getByRole("list", { name: "Chosen competitors" });
    expect(within(chosen).getAllByRole("listitem").map((li) => li.textContent)).toEqual(rivals.slice(0, 4));
    expect(screen.getByRole("button", { name: "Run the report" })).toBeDisabled(); // nothing changed yet

    await userEvent.click(screen.getByRole("button", { name: `Remove ${rivals[0]}` }));
    await userEvent.type(screen.getByLabelText(`Compare ${sampleReport.company} against`), "Globex{enter}");
    await userEvent.click(screen.getByRole("button", { name: "Run the report" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/jobs/j9"));
    expect(posted).toEqual([
      { website: sampleReport.website, competitors: [...rivals.slice(1, 4), "Globex"].slice(0, 4), refresh: false },
    ]);
  });

  it("groups recommendations into Now and Next; 18+ months goes under Next", async () => {
    handler = () => jsonResponse(200, sampleReport);
    await renderAt("/r/northwind-robotics");
    const section = (await screen.findByRole("heading", { level: 2, name: "Recommendations" })).closest("section")!;
    const columns = within(section).getAllByRole("heading", { level: 3 });
    expect(columns.map((h) => h.textContent)).toEqual(["Now", "Next"]);
    const next = columns[1]!.closest("div")!.parentElement!;
    expect(within(next).getByText("License Orchestration Software for Third-Party Robots")).toBeInTheDocument();
    expect(within(next).getByText("Partner With a European Integrator")).toBeInTheDocument();
    expect(within(section).queryByText("Later")).not.toBeInTheDocument();
  });

  it("shows a free account's copy with Upgrade to Pro where parts are left out", async () => {
    const free = {
      ...sampleReport,
      risks: [],
      recommendations: [],
      swot: { strengths: [], weaknesses: [], opportunities: [], threats: [] },
      sources: [],
      locked: { plan: "pro" as const, rivals: 2, risks: 4, recommendations: 5, swot: 12, sources: 18 },
    };
    handler = () => jsonResponse(200, free);
    await renderAt("/r/northwind-robotics");
    expect(await screen.findByText("2 more competitors in the full report")).toBeInTheDocument();
    expect(screen.getByText("Risks Are a Pro Feature")).toBeInTheDocument();
    expect(screen.getByText(/The full report lists 4 risks/)).toBeInTheDocument();
    expect(screen.getByText("Recommendations Are a Pro Feature")).toBeInTheDocument();
    expect(screen.getByText("The SWOT Analysis Is a Pro Feature")).toBeInTheDocument();
    expect(screen.getByText(/a SWOT analysis of 12 points/)).toBeInTheDocument();
    expect(screen.getByText("Sources Are a Pro Feature")).toBeInTheDocument();
    expect(screen.getByText(/18 sources for the parts shown here/)).toBeInTheDocument();
    const upgrades = screen.getAllByRole("link", { name: "Upgrade to Pro" });
    expect(upgrades).toHaveLength(5);
    expect(upgrades[0]).toHaveAttribute("href", "/pricing?plan=pro");
    // the header still counts the sources the parts shown cite
    expect(screen.getByText("Sources cited").nextElementSibling).toHaveTextContent("18");
    // the sidebar greys out the left-out sections, each with a Get Pro chip
    const nav = screen.getByRole("navigation", { name: "Report sections" });
    const getPro = within(nav).getAllByRole("link", { name: "Get Pro" });
    expect(getPro).toHaveLength(4);
    expect(getPro.map((l) => l.previousElementSibling?.textContent)).toEqual(["SWOT", "Risks", "Recommendations", "Sources"]);
    expect(getPro[0]).toHaveAttribute("href", "/pricing?plan=pro");
    expect(within(nav).getByRole("link", { name: "SWOT" })).toHaveClass("text-ink-3");
    expect(within(nav).getByRole("link", { name: "Key Findings" })).not.toHaveClass("text-ink-3");
    cleanup();

    handler = () => jsonResponse(200, sampleReport); // the whole report: no placeholders
    await renderAt("/r/northwind-robotics");
    await screen.findByRole("heading", { level: 1, name: sampleReport.company });
    expect(screen.queryByRole("link", { name: "Upgrade to Pro" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Get Pro" })).not.toBeInTheDocument();
  });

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
    for (const name of ["Key Findings", "Competitive Positioning", "Company Profiles", "SWOT Analysis", "Risks and Threats", "Recommendations", "Sources"]) {
      expect(screen.getByRole("heading", { level: 2, name })).toBeInTheDocument();
    }
    expect(screen.getAllByRole("link", { name: /^Source 3:/ }).length).toBeGreaterThan(0);
    // The chart's tooltip reasoning, once, right under the dot chart (in the same card).
    const why = screen.getByRole("region", { name: "Why These Scores" });
    expect(screen.getByRole("list", { name: "Scores by dimension, 1 to 10" }).closest(".card")).toContainElement(why);
    expect(within(why).getAllByRole("heading", { level: 4 })).toHaveLength(6);
    expect(screen.getAllByRole("heading", { name: "Why These Scores" })).toHaveLength(1);
    expect(document.getElementById("source-9")).toHaveTextContent("Tailspin Dynamics bets on cheap picking robots");
    expect(document.title).toBe("Northwind Robotics Competitor Analysis · Compete");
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
    expect(screen.getByRole("region", { name: "Why These Scores" })).toBeInTheDocument();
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
    expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent("This Report Isn't Available");
    expect(screen.getByText(/private to the account that made them/)).toBeInTheDocument();
    expect(screen.getByLabelText("Company name or website")).toBeInTheDocument();
  });
});

describe("Signed out", () => {
  /** Accounts set up; signed out until `signIn()`. Like the API: signed out, the featured (sample) reports only. */
  const signedOutHandler = () => {
    const state = { signedIn: false };
    handler = (url) => {
      if (url === "/api/access")
        return jsonResponse(200, {
          required: true, granted: state.signedIn, role: state.signedIn ? "visitor" : null, google: true, email: true,
          identity: state.signedIn ? { kind: "google", name: "Jane Doe", email: "jane@contoso.example" } : null,
        });
      if (!state.signedIn) {
        if (url === "/api/reports") return jsonResponse(200, { featured: sampleList.featured, recent: [] });
        if (url === `/api/reports/${sampleReport.slug}`) return jsonResponse(200, sampleReport);
        if (url.startsWith("/api/reports/")) return jsonResponse(404, { detail: "There's no report at this link that you can open." });
        return jsonResponse(401, { detail: "Sign in to continue." });
      }
      return url === "/api/reports" ? jsonResponse(200, sampleList) : jsonResponse(404, { detail: "Not found." });
    };
    return state;
  };

  it("shows the landing page, with Get Started and Sign In, until someone signs in", async () => {
    signedOutHandler();
    await renderAt("/");
    const getStarted = await screen.findAllByRole("link", { name: /^Get Started/ });
    expect(getStarted.length).toBeGreaterThan(1);
    getStarted.forEach((link) => expect(link).toHaveAttribute("href", "/signup"));
    screen.getAllByRole("link", { name: "Sign In" }).forEach((link) => expect(link).toHaveAttribute("href", "/login"));
    expect(screen.queryByRole("search")).not.toBeInTheDocument();
    expect(screen.queryByText(/access code|invite|guest/i)).not.toBeInTheDocument();
  });

  it("shows the sample companies' live signals on the landing page, and nothing while there are none", async () => {
    const state = signedOutHandler();
    const base = handler;
    let demo: unknown[] = [
      { company: "Northwind Robotics", source: "filings", title: "Filed an 8-K: directors or officers changed", score: 4,
        why: "A leadership change mid-quarter.", occurred_at: "2026-12-02", detected_at: "2026-12-02T10:00:00Z",
        evidence_url: "https://www.sec.gov/x" },
    ];
    handler = (url, init) => (url === "/api/signals/demo" ? jsonResponse(200, demo) : base(url, init));
    await renderAt("/");
    const section = await screen.findByRole("region", { name: "What Changed at the Sample Companies This Week." });
    expect(within(section).getByText("Filed an 8-K: directors or officers changed")).toBeInTheDocument();
    expect(within(section).getByText(/A leadership change mid-quarter/)).toBeInTheDocument();
    expect(within(section).getByRole("link", { name: "Track your own companies with Pro" })).toHaveAttribute("href", "/pricing?plan=pro");
    cleanup();
    demo = [];
    await renderAt("/");
    await screen.findAllByRole("link", { name: /^Get Started/ });
    expect(screen.queryByText("Signals, live")).not.toBeInTheDocument();
    expect(state.signedIn).toBe(false);
  });

  it("shows how accurate the reports are, from the live figures", async () => {
    handler = (url) =>
      url === "/api/quality"
        ? jsonResponse(200, {
            reports: 18, archived_reports: 40, fact_checked_reports: 3, claims_checked: 165, claims_unchecked: 5,
            backed_as_written: 128, corrected: 29,
            removed: 8, avg_sources: 34, avg_searches: 22, avg_seconds: 86, avg_rivals: 4, source_domains: 210,
            first_report: "2026-11-20", last_report: "2026-11-30",
            months: [{ month: "2026-11", reports: 18, checked: 165, backed_as_written: 0.776 }],
            updated_at: "2026-12-01T00:00:00Z",
          })
        : jsonResponse(404, { detail: "Not found." });
    await renderAt("/quality");
    expect(await screen.findByRole("heading", { level: 1, name: "How Accurate Is Compete?" })).toBeInTheDocument();
    expect(await screen.findByText("claims fact-checked")).toBeInTheDocument();
    expect(screen.getByText("78%")).toBeInTheDocument(); // 128 of 165 backed as written
    expect(screen.getByRole("img", { name: /Of 165 claims: 78% backed as written, 18% corrected, 5% removed/ })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "How the Check Works" })).toBeInTheDocument();
    // the sample and the coverage are stated, not implied to be every report and every claim
    expect(screen.getByText(/The latest 18 of 40 reports/)).toBeInTheDocument();
    expect(screen.getByText(/165 of 170 cited claims \(97%\) got a verdict/)).toBeInTheDocument();
  });

  it("tells search engines what each public page is, and keeps private ones out", async () => {
    const meta = (key: string) =>
      document.head.querySelector<HTMLMetaElement>(`meta[name="${key}"], meta[property="${key}"]`)?.content ?? null;
    const canonical = () => document.head.querySelector<HTMLLinkElement>('link[rel="canonical"]')?.href ?? "";

    signedOutHandler();
    await renderAt("/pricing?plan=pro");
    await waitFor(() => expect(document.title).toBe("Choose Pro · Compete"));
    expect(meta("description")).toMatch(/^Compete's plans: Starter is free/);
    expect(meta("og:title")).toBe("Choose Pro · Compete");
    expect(canonical()).toMatch(/\/pricing$/); // no query string
    expect(meta("robots")).toBeNull();
    cleanup();

    signedOutHandler();
    await renderAt(`/r/${sampleReport.slug}`); // a sample report: indexable, described by its headline
    await waitFor(() => expect(document.title).toBe(`${sampleReport.company} Competitor Analysis · Compete`));
    expect(meta("description")).toContain(sampleReport.headline);
    expect(meta("robots")).toBeNull();
    cleanup();

    signedOutHandler();
    await renderAt("/login");
    await waitFor(() => expect(meta("robots")).toBe("noindex, nofollow"));
  });

  it("links to the docs site and the API reference from the header", async () => {
    for (const path of ["/", "/pricing", "/r/northwind-robotics"]) {
      // the landing page, a public page, and the app's own header (a report)
      if (path === "/r/northwind-robotics") {
        handler = (url) =>
          url.startsWith("/api/company-facts/") ? jsonResponse(404, { detail: "No facts." }) : jsonResponse(200, sampleReport);
      } else {
        signedOutHandler();
      }
      await renderAt(path);
      const header = await screen.findByRole("navigation", { name: "Main" });
      expect(within(header).getByRole("link", { name: "Docs" })).toHaveAttribute("href", "/docs/");
      expect(within(header).getByRole("link", { name: "API" })).toHaveAttribute("href", "/docs/api");
      cleanup();
    }
  });

  it("has the site's links in the footer of every page, and the terms on sign-up", async () => {
    const expected = [
      ["Pricing", "/pricing"],
      ["Accuracy", "/quality"],
      ["API docs", "/docs/api"],
      ["Terms of Service", "/terms"],
      ["Privacy Policy", "/privacy"],
      ["Docs", "/docs/"], // the docs site, loaded by the browser rather than the app
    ];
    for (const path of ["/", "/signup", "/login", "/pricing", "/terms"]) {
      signedOutHandler();
      await renderAt(path);
      const footer = await screen.findByRole("navigation", { name: "Site" });
      expect(within(footer).getAllByRole("link").map((l) => [l.textContent, l.getAttribute("href")])).toEqual(expected);
      if (path === "/signup") {
        expect(screen.getByText(/By creating an account, you agree to the/)).toBeInTheDocument();
      }
      cleanup();
    }
    // Signed in, too.
    handler = (url) => (url === "/api/reports" ? jsonResponse(200, sampleList) : jsonResponse(404, { detail: "Not found." }));
    await renderAt("/");
    expect(await screen.findByRole("navigation", { name: "Site" })).toBeInTheDocument();
  });

  it("links the sample reports, which open without an account", async () => {
    signedOutHandler();
    const router = await renderAt("/");
    const samples = await screen.findByRole("region", { name: /^Read a Sample Report/ });
    const card = within(samples).getByRole("link", { name: /^Northwind Robotics/ });
    expect(card).toHaveTextContent(/vs Contoso Automation/); // who it's compared with, on the card
    await userEvent.click(card);

    expect(await screen.findByRole("heading", { level: 1, name: "Northwind Robotics" })).toBeInTheDocument();
    expect(screen.getByText("Sample report.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Regenerate/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Sign out" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Sign In" })).not.toBeInTheDocument(); // Get Started's page has it

    await userEvent.click(screen.getByRole("link", { name: "Get Started" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/signup"));
    expect(await screen.findByRole("heading", { level: 1, name: "Get Started" })).toBeInTheDocument();
  });

  it("shows the landing page for any other report", async () => {
    signedOutHandler();
    const router = await renderAt("/r/someone-elses");
    expect(await screen.findByRole("heading", { level: 1, name: /See Where Any Company Stands/ })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/");
    expect(screen.queryByText("Sample report.")).not.toBeInTheDocument();
  });

  it("opens straight away when signed in", async () => {
    signedOutHandler().signedIn = true;
    await renderAt("/");
    await screen.findByRole("link", { name: /^Northwind Robotics/ });
    expect(screen.getByRole("search")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /^Get Started/ })).not.toBeInTheDocument();
  });

  it("goes back to the landing page when the API says you're signed out", async () => {
    handler = (url) =>
      url === "/api/access"
        ? jsonResponse(200, { required: true, granted: true, role: "visitor", google: true, email: true, identity: null })
        : jsonResponse(401, { detail: "Sign in to continue." });
    await renderAt("/");
    expect((await screen.findAllByRole("link", { name: /^Get Started/ })).length).toBeGreaterThan(0);
  });

  it("sends signed-in people from the sign-up and log-in pages to the app", async () => {
    for (const path of ["/signup", "/login"]) {
      signedOutHandler().signedIn = true;
      const router = createMemoryRouter(routes, { initialEntries: [path] });
      const { unmount } = render(<RouterProvider router={router} />);
      await screen.findByRole("link", { name: /^Northwind Robotics/ });
      expect(router.state.location.pathname).toBe("/");
      unmount();
    }
  });
});

describe("Sign out and admin", () => {
  const event = (overrides: Record<string, string | null>) => ({
    at: new Date().toISOString(),
    who: "google:1001",
    label: "Jane Doe",
    ip: "192.0.2.50",
    user_agent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/140.0 Safari/537.36",
    detail: "",
    event: "visit",
    person: "Jane Doe",
    email: "jane@contoso.example",
    ...overrides,
  });

  /** A server with the given role signed in (the admin is an account like anyone else); records the requests it gets. */
  const server = (role: "visitor" | "admin" | null) => {
    const state = { role, calls: [] as string[] };
    handler = (url, init) => {
      state.calls.push(`${init?.method ?? "GET"} ${url}`);
      if (url === "/api/access" && !init?.method)
        return jsonResponse(200, {
          required: true, granted: !!state.role, role: state.role, google: true, email: true,
          identity:
            state.role === "admin"
              ? { kind: "email", name: "The Admin", email: "admin@compete.example" }
              : state.role
                ? { kind: "google", name: "Jane Doe", email: "jane@contoso.example" }
                : null,
        });
      if (url === "/api/access/logout") {
        state.role = null;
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
      if (url.startsWith("/api/admin/users/page")) {
        const all = (handler(url.replace(/\/page.*/, ""), undefined) as Response).clone();
        return all.json().then((rows: { name: string; email: string; plan: string; ips: { ip: string }[] }[]) => {
          const params = new URL(url, "http://x").searchParams;
          const q = (params.get("q") ?? "").toLowerCase();
          const plan = params.get("plan") ?? "";
          const found = rows.filter(
            (u) =>
              (!plan || u.plan === plan) &&
              (!q || u.name.toLowerCase().includes(q) || u.email.toLowerCase().includes(q) || u.ips.some((s) => s.ip.includes(q))),
          );
          return jsonResponse(200, { total: found.length, users: found });
        }) as unknown as Response;
      }
      if (url === "/api/admin/users") {
        const user = (over: Record<string, unknown>) => ({
          admin: false, plan: "starter", plan_source: null, subscribed: false, team: null, sign_ins: 1, visits: 1,
          views: 0, reports: 0, used: 0, limit: 200, period: "total", watches: 0, tracked: 0, api_keys: 0, user_agent: "",
          first_seen: null, ips: [], ...over,
        });
        return jsonResponse(200, [
          user({
            key: "google:1001", kind: "google", name: "Jane Doe", email: "jane@contoso.example", plan: "pro",
            subscribed: true, limit: 3000, period: "month", used: 300, reports: 5, last_seen: new Date().toISOString(),
            user_agent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/140.0 Safari/537.36",
            ips: [
              { ip: "192.0.2.50", events: 7, first_seen: new Date(Date.now() - 86_400_000).toISOString(), last_seen: new Date().toISOString() },
              { ip: "198.51.100.23", events: 2, first_seen: null, last_seen: new Date(Date.now() - 3_600_000).toISOString() },
            ],
          }),
          user({
            key: "email:e1", kind: "email", name: "Sam Lee", email: "sam@fabrikam.example",
            last_seen: new Date(Date.now() - 86_400_000).toISOString(), ips: [{ ip: "203.0.113.77", events: 1, first_seen: null, last_seen: new Date().toISOString() }],
          }),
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
            key: "email:e1", kind: "email", name: "Sam Lee", email: "sam@fabrikam.example", first_seen: null, last_seen: new Date().toISOString(),
            sign_ins: 5, visits: 9, views: 6, reports: [], plan: "pro", plan_source: "stripe", plan_subscribed: true,
          },
        ]);
      }
      if (url === "/api/admin/log") {
        return jsonResponse(200, [
          event({ event: "view_report", detail: "northwind-robotics" }),
          event({ event: "failed", who: null, label: "Not signed in", ip: "198.51.100.23", user_agent: "curl/8.7", person: null, email: null }),
          event({ event: "google" }),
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
    expect(toggle).toHaveClass("bg-accent-soft", "border-accent"); // on: filled, not just a word
    await userEvent.click(toggle);
    const off = await screen.findByRole("button", { name: "Make it a public sample" });
    expect(off).toHaveAttribute("aria-pressed", "false");
    expect(off).not.toHaveClass("bg-accent-soft");
    expect(state.calls).toContain(`PUT /api/admin/reports/${sampleReport.slug}/featured`);
  });

  it("offers the admin Add to evals on a live report, for the version it is", async () => {
    const state = server("admin");
    const base = handler;
    const version = (id: number, generated_at: string) => ({ id, slug: sampleReport.slug, company: sampleReport.company,
      generated_at, model: "gpt-6-luna", headline: "h", sources: 10, research_rounds: 1, duration_seconds: 60,
      average: 7, scores: [], rivals: [] });
    handler = (url, init) => {
      if (url === `/api/admin/archive/companies/${sampleReport.slug}`)
        return jsonResponse(200, { key: sampleReport.slug, company: sampleReport.company, sector: sampleReport.sector,
          versions: [version(4, sampleReport.generated_at), version(7, "2026-12-30T09:00:00Z")] });
      if (url === "/api/admin/evals/cases") return jsonResponse(200, []);
      if (url === "/api/admin/tasks" && init?.method === "POST") {
        state.calls.push(`POST /api/admin/tasks ${String(init.body)}`);
        return jsonResponse(202, { id: "r1", task: "evals_add", title: "Add to evals", status: "queued", progress: 0,
          message: "Waiting for 1 run of “Add to evals” to finish", params: {}, started_at: "2026-12-04T10:00:00Z",
          finished_at: null, log: [], result: null, has_download: false });
      }
      if (url === "/api/admin/tasks/r1")
        return jsonResponse(200, { id: "r1", task: "evals_add", title: "Add to evals", status: "queued", progress: 0,
          message: "Waiting for 1 run of “Add to evals” to finish", params: {}, started_at: "2026-12-04T10:00:00Z",
          finished_at: null, log: [], result: null, has_download: false });
      return base(url, init);
    };
    await renderAt(`/r/${sampleReport.slug}`);
    const bar = await screen.findByRole("region", { name: "Eval set" });
    await userEvent.click(within(bar).getByRole("button", { name: "Add to evals" }));
    await userEvent.click(within(bar).getByRole("button", { name: "Yes, add it" }));
    // the version this report is (generated when it was), not just the newest
    await waitFor(() => expect(state.calls).toContain('POST /api/admin/tasks {"task":"evals_add","report_ids":[4]}'));
    expect(await within(bar).findByText("Waiting for 1 run of “Add to evals” to finish")).toBeInTheDocument();
  });

  it("doesn't offer visitors the public-sample button", async () => {
    server("visitor");
    await renderAt(`/r/${sampleReport.slug}`);
    await screen.findByRole("heading", { level: 1, name: sampleReport.company });
    expect(screen.queryByRole("button", { name: /public sample/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Eval set" })).not.toBeInTheDocument();
  });

  it("signs out to the landing page", async () => {
    const state = server("visitor");
    await renderAt("/");
    expect(screen.queryByRole("link", { name: "Admin" })).not.toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    expect((await screen.findAllByRole("link", { name: /^Get Started/ })).length).toBeGreaterThan(0);
    expect(state.calls).toContain("POST /api/access/logout");
  });

  it("calls a visitor's list their own reports", async () => {
    server("visitor");
    await renderAt("/");
    expect(await screen.findByRole("heading", { name: "My Reports" })).toBeInTheDocument();
  });

  it("lists only your reports, newest first, without the watched ones", async () => {
    const state = server("visitor");
    const base = handler;
    const summary = (slug: string, company: string, day: number) => ({
      ...sampleList.recent[0]!, slug, company, generated_at: `2026-11-${String(day).padStart(2, "0")}T09:00:00Z`,
    });
    const requested: string[] = [];
    handler = (url, init) => {
      requested.push(url);
      return url === "/api/reports"
        ? jsonResponse(200, { featured: [], recent: [summary("acme", "Acme", 3), summary("zenith", "Zenith", 20), summary("orbit", "Orbit", 11)] })
        : base(url, init);
    };
    await renderAt("/");
    const mine = await screen.findByRole("region", { name: "My Reports" });
    expect(within(mine).getAllByRole("link").map((l) => l.getAttribute("href"))).toEqual(["/r/zenith", "/r/orbit", "/r/acme"]);
    expect(screen.queryByRole("region", { name: /Watched/ })).not.toBeInTheDocument();
    expect(requested).not.toContain("/api/watches"); // not even asked for
    expect(state.role).toBe("visitor");
  });

  it("puts the admin panel in the admin's account page, as a submenu", async () => {
    server("admin");
    await renderAt("/");
    const account = await screen.findByTitle("Signed in with email as admin@compete.example");
    expect(screen.queryByRole("link", { name: "Admin" })).not.toBeInTheDocument(); // no button of its own
    await userEvent.click(account);
    const menu = (await screen.findAllByRole("navigation", { name: "Account and admin" })).at(-1)!;
    expect(within(menu).getByRole("link", { name: "Account" })).toHaveAttribute("aria-current", "page");
    expect(within(menu).getByRole("link", { name: "Overview" })).toHaveAttribute("href", "/account/admin");
    expect(within(menu).getByRole("link", { name: /^Users/ })).toHaveAttribute("href", "/account/admin/users");
    await userEvent.click(within(menu).getByRole("link", { name: "Overview" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
  });

  it("lets the admin pause and reopen sign-ins from the overview", async () => {
    const state = server("admin");
    let open = true;
    const base = handler;
    handler = (url, init) => {
      if (url === "/api/admin/logins") {
        state.calls.push(`${init?.method ?? "GET"} ${url}`);
        if (init?.method === "PUT") open = (JSON.parse(String(init.body)) as { open: boolean }).open;
        return jsonResponse(200, { open });
      }
      return base(url, init);
    };
    await renderAt("/account/admin");
    const panel = await screen.findByRole("region", { name: /^Sign-ins/ });
    expect(await within(panel).findByText("Open")).toBeInTheDocument();
    await userEvent.click(within(panel).getByRole("button", { name: "Pause sign-ins" }));
    expect(await within(panel).findByText("Paused: in beta")).toBeInTheDocument();
    expect(state.calls).toContain("PUT /api/admin/logins");
    expect(open).toBe(false);
    await userEvent.click(within(panel).getByRole("button", { name: "Open sign-ins" }));
    await waitFor(() => expect(open).toBe(true));
  });

  it("takes an old /admin address to the same section in the account page", async () => {
    server("admin");
    const router = await renderAt("/admin/plans?x=1");
    await waitFor(() => expect(router.state.location.pathname).toBe("/account/admin/plans"));
    expect(router.state.location.search).toBe("?x=1");
  });

  it("shows no menu on a customer's account page", async () => {
    server("visitor");
    await renderAt("/account");
    await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByRole("navigation", { name: "Account and admin" })).not.toBeInTheDocument();
  });

  it("puts the links on the left, and the account, sign-out and the theme on the right, in that order", async () => {
    server("admin");
    await renderAt("/");
    const account = await screen.findByTitle("Signed in with email as admin@compete.example");
    const header = screen.getByRole("banner");
    const order = [
      account,
      within(header).getByRole("button", { name: "Sign out" }),
      within(header).getByRole("button", { name: /^Switch to (light|dark) theme$/ }),
    ];
    for (const [a, b] of order.slice(0, -1).map((el, i) => [el, order[i + 1]!] as const)) {
      expect(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
    // API sits with the logo, before everything on the right; signed in, the plans are behind Upgrade
    const main = within(header).getByRole("navigation", { name: "Main" });
    expect(within(main).getByRole("link", { name: "API" })).toBeInTheDocument();
    expect(within(main).queryByRole("link", { name: "Pricing" })).not.toBeInTheDocument();
    expect(main.compareDocumentPosition(order[0]!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(header).queryByRole("button", { name: "Reports" })).not.toBeInTheDocument();
  });

  it("hides sign out when the app is open", async () => {
    await renderAt("/");
    await screen.findByRole("link", { name: /^Northwind Robotics/ });
    expect(screen.queryByRole("button", { name: "Sign out" })).not.toBeInTheDocument();
  });

  it("sends visitors who reach the admin page to the home page", async () => {
    const state = server("visitor");
    const router = await renderAt("/account/admin");
    await screen.findByRole("link", { name: /^Northwind Robotics/ });
    expect(router.state.location.pathname).toBe("/");
    expect(state.calls.some((c) => c.includes("/api/admin/"))).toBe(false);
  });

  it("sends everyone to the home page from /admin when the app is open", async () => {
    const router = await renderAt("/account/admin");
    await screen.findByRole("link", { name: /^Northwind Robotics/ });
    expect(router.state.location.pathname).toBe("/");
  });

  it("shows the admin who asked for which plan", async () => {
    server("admin");
    await renderAt("/account/admin/plans");
    const section = await screen.findByRole("region", { name: "Plan Requests" });
    expect(within(section).getByText("Pro")).toBeInTheDocument();
    expect(within(section).getByText(/annual/)).toBeInTheDocument();
    expect(within(section).getByRole("link", { name: "lee@fabrikam.example" })).toHaveAttribute("href", "mailto:lee@fabrikam.example");
    expect(within(section).getByText("We track 6 rivals.")).toBeInTheDocument();
  });

  it("lets the admin issue an API key for any account and lists everyone's", async () => {
    const state = server("admin");
    await renderAt("/account/admin/keys");
    const section = await screen.findByRole("region", { name: "API Keys" });
    expect(within(section).getByText("Sales dashboard")).toBeInTheDocument();
    expect(within(section).getByText("jane@contoso.example")).toBeInTheDocument();

    const account = within(section).getByLabelText("Account");
    expect(within(account).getAllByRole("option").map((o) => o.getAttribute("value"))).toEqual(["google:1001", "email:e1"]);
    await userEvent.selectOptions(account, "email:e1");
    await userEvent.type(within(section).getByLabelText("Key name"), "Sam's script");
    await userEvent.click(within(section).getByRole("button", { name: "Issue key" }));
    expect(await within(section).findByText("cmp_live_Zz9qSECRET")).toBeInTheDocument();
    expect(state.calls).toContain("POST /api/admin/keys");
  });

  it("shows the admin who signed up and what they did", async () => {
    server("admin");
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    await renderAt("/account/admin");
    await screen.findByRole("heading", { level: 1, name: "Overview" });
    expect((await screen.findByText("Accounts", { selector: "dt" })).nextSibling).toHaveTextContent("2");
    const nav = screen.getAllByRole("navigation", { name: "Account and admin" }).at(-1)!; // the sidebar

    // Users (Accounts merged in): a row opens to the reports the account generated
    await userEvent.click(within(nav).getByRole("link", { name: /^Users/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Show details for Jane Doe" }));
    const janeReports = await screen.findByRole("list", { name: "Reports generated by Jane Doe" });
    expect(within(janeReports).getByRole("link", { name: "Northwind Robotics" })).toHaveAttribute("href", "/r/northwind-robotics");
    expect(within(janeReports).getByText("tailspin-toys")).toBeInTheDocument(); // expired: no link
    await userEvent.click(screen.getByRole("button", { name: "Copy 2 emails" }));
    expect(writeText).toHaveBeenCalledWith("jane@contoso.example, sam@fabrikam.example");

    await userEvent.click(within(nav).getByRole("link", { name: /^Activity/ }));
    const activity = await screen.findByRole("region", { name: "Activity" });
    expect(within(activity).getByRole("link", { name: "northwind-robotics" })).toHaveAttribute("href", "/r/northwind-robotics");
    expect(within(activity).getAllByText("Chrome on macOS")).toHaveLength(3);
    expect(within(activity).getByText("Signed in with Google")).toBeInTheDocument();
    expect(within(activity).getByText("Failed sign-in")).toBeInTheDocument();
    expect(within(activity).getAllByText("Jane Doe · jane@contoso.example")).toHaveLength(3);
    expect(within(activity).getByText("Bot or script")).toBeInTheDocument();
    expect(within(activity).getByText("198.51.100.23")).toBeInTheDocument();

    await userEvent.selectOptions(within(activity).getByRole("combobox"), "Not signed in");
    expect(within(activity).getAllByRole("row")).toHaveLength(2); // header + one
  });

  it("has a section for each part of the admin panel, each at its own address", async () => {
    server("admin");
    const router = await renderAt("/account/admin");
    expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
    const nav = screen.getAllByRole("navigation", { name: "Account and admin" }).at(-1)!;
    expect(within(nav).getAllByRole("link").map((l) => l.textContent?.replace(/\d+$/, ""))).toEqual([
      "Account", "Overview", "Users", "Visitors", "Activity", "Plan Requests", "Reports", "Performance", "Model Quality", "Eval Set", "API Keys", "Server Tasks",
    ]);
    // grouped: People, Reports, Quality, Operations
    for (const [group, first] of [["People", "Users"], ["Reports", "Reports"], ["Quality", "Performance"], ["Operations", "API Keys"]] as const) {
      expect(within(within(nav).getByRole("list", { name: group })).getAllByRole("link")[0]).toHaveTextContent(first);
    }
    expect(within(nav).getByRole("link", { name: "Overview" })).toHaveAttribute("aria-current", "page");

    // The overview links to each section, with its count.
    const card = await screen.findByRole("link", { name: /^Plan Requests\s*1\s*Plans people chose/ }); // the overview card
    await userEvent.click(card);
    expect(router.state.location.pathname).toBe("/account/admin/plans");
    expect(await screen.findByRole("heading", { level: 1, name: /^Plan Requests/ })).toBeInTheDocument();
    expect(within(nav).getByRole("link", { name: /^Plan Requests/ })).toHaveAttribute("aria-current", "page");
    expect(screen.queryByRole("region", { name: "Accounts" })).not.toBeInTheDocument(); // one section at a time
    expect(document.title).toBe("Plan Requests · Admin · Compete");
  });

  it("keeps each merged section's old address, and shows its views as tabs", async () => {
    server("admin");
    let router = await renderAt("/account/admin/history?company=nvidia");
    await waitFor(() => expect(router.state.location.pathname).toBe("/account/admin/reports/by-company"));
    expect(router.state.location.search).toBe("?company=nvidia");
    const reportViews = await screen.findByRole("navigation", { name: "Reports views" });
    expect(within(reportViews).getByRole("link", { name: "By company" })).toHaveAttribute("aria-current", "page");
    expect(within(reportViews).getByRole("link", { name: "All versions" })).toHaveAttribute("href", "/account/admin/reports");
    cleanup();

    router = await renderAt("/account/admin/explained");
    await waitFor(() => expect(router.state.location.pathname).toBe("/account/admin/quality"));
    const quality = await screen.findByRole("navigation", { name: "Model Quality views" });
    expect(within(quality).getByRole("link", { name: "Explained" })).toHaveAttribute("aria-current", "page");
    expect(within(quality).getByRole("link", { name: "Results" })).toHaveAttribute("href", "/account/admin/quality/results");
    cleanup();

    router = await renderAt("/account/admin/reports/nope"); // no such view: the section
    await waitFor(() => expect(router.state.location.pathname).toBe("/account/admin/reports"));
  });

  it("sends an unknown admin section, like the old access codes, to the overview", async () => {
    for (const path of ["/admin/nope", "/admin/codes"]) {
      server("admin");
      const router = createMemoryRouter(routes, { initialEntries: [path] });
      const { unmount } = render(<RouterProvider router={router} />);
      await screen.findByRole("heading", { level: 1, name: "Overview" });
      expect(router.state.location.pathname).toBe("/account/admin");
      unmount();
    }
  });

  it("shows the admin how reports are performing, with the eval results", async () => {
    const state = server("admin");
    const base = handler;
    const result = { case: "rittal", ok: true, rivals: 4, claims: 41, uncited: 0, bad_citations: 0, backed_as_written: 0.79,
      corrected: 7, removed: 2, precision: 0.73, judged: 15, seconds: 91, tokens: 120000, error: null, lookups: 6, missed: 1 };
    const dist = { median: 86, p95: 120, mean: 90 };
    const cases = [
      { name: "rittal", company: "Rittal", sector: "Industrial", pages: 28, lookups: 6, report_id: 12, where: "server" },
      { name: "anthropic-pbc", company: "Anthropic", sector: "AI", pages: 31, lookups: 9, report_id: null, where: "repo" },
    ];
    handler = (url, init) => {
      if (url === "/api/admin/signals/metrics")
        return jsonResponse(200, {
          days: 30, tracked: 5, signals: 40, high: 6, triaged: 30, why: 27, why_dropped: 2, refined: 4,
          per_day: [["2026-12-01", 3, 1]],
          by_source: [{ source: "filings", signals: 10, useful: 3, not_useful: 2 }], // 60%: no other figure on the page
          checks: [{ source: "filings", checks: 5, failing: 1 }],
          evals: [{ at: "2026-12-04T10:00:00Z", cases: 13, precision: 1, recall: 0.92, score_agreement: 1, grounding: 0.9, whys: 10,
            results: [{ case: "jobs-noise", problems: ["raised what isn't expected: jobs.total"] }] }],
        });
      if (url.startsWith("/api/admin/evals")) {
        state.calls.push(`${init?.method ?? "GET"} ${url}`);
        if (url === "/api/admin/evals/cases" && !init?.method) return jsonResponse(200, cases);
        return init?.method === "DELETE" ? new Response(null, { status: 204 }) : jsonResponse(200, {});
      }
      return url === "/api/admin/metrics"
        ? jsonResponse(200, {
            reports: { total: 3, last_30_days: 3, seconds: dist, tokens: dist, searches: dist, sources: dist, rivals: dist,
              fact_checked: 3, claims_checked: 100, backed_as_written: 80, corrected: 12, removed: 8,
              per_day: [["2026-12-01", 3]], models: { "gpt-6-luna": 3 } },
            failures: [{ step: "research", kind: "quota", service: "Tavily", count: 2 }],
            failures_per_day: [["2026-12-01", 2]],
            evals: [{ at: "2026-12-01T10:00:00Z", passed: false, problems: ["precision fell from 95% to 73%"], results: [result], baseline: {} }],
            eval_baseline: { precision: 0.947, backed_as_written: 0.812 },
            monitoring: { reports: 2, claims: 30, precision: 0.77, per_day: [["2026-11-30", null, 0], ["2026-12-01", 0.77, 2]],
              recent: [
                { version: 7, slug: "nvidia-vs-amd", company: "NVIDIA", at: "2026-12-01T09:00:00Z", judged: 15, supported: 15, precision: 1 },
                { version: 6, slug: "rittal", company: "Rittal", at: "2026-12-01T08:00:00Z", judged: 15, supported: 9, precision: 0.6 },
              ] },
            running: 1, waiting: 0, updated_at: "2026-12-01T10:00:00Z",
          })
        : base(url, init);
    };
    await renderAt("/account/admin/performance");
    expect(await screen.findByRole("heading", { level: 2, name: "Report Quality Evals" })).toBeInTheDocument();
    expect(screen.getByText("80%")).toBeInTheDocument(); // 80 of 100 claims backed as written
    expect(screen.getByRole("rowheader", { name: "rittal" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Lookups (not saved)" })).toBeInTheDocument();
    expect(screen.getByRole("row", { name: /^rittal/ })).toHaveTextContent("6 (1)");
    expect(screen.getByText("precision fell from 95% to 73%")).toBeInTheDocument();
    expect(screen.getByText("Tavily")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Reports a day, last 30 days" })).toBeInTheDocument();
    // live monitoring: the chart, the latest judged reports, and the one under the baseline flagged
    expect(screen.getByRole("heading", { level: 2, name: "Live Quality Monitoring" })).toBeInTheDocument();
    const chart = screen.getByRole("group", { name: "Judged precision a day, last 30 days" });
    // each day judged is a dot you can hover or focus, with what it means
    const dot = within(chart).getByRole("button", { name: /an independent judge found 77% of the claims/ });
    expect(dot).toHaveAccessibleName(expect.stringMatching(/across 2 reports, 18 points below the eval baseline\.$/));
    await userEvent.hover(dot);
    const tip = screen.getByRole("tooltip");
    expect(tip).toHaveTextContent("77% of judged claims backed by their sources");
    expect(tip).toHaveTextContent("18 points below the eval baseline (95%)");
    expect(tip).toHaveTextContent(/Each dot is one day/);
    // and what the baseline is, and how both are measured
    await userEvent.click(screen.getByText("How to read this chart"));
    expect(screen.getByText("The dashed line: the eval baseline")).toBeVisible();
    expect(screen.getByText(/The baseline is the baseline committed with the code/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "NVIDIA" })).toHaveAttribute("href", "/r/nvidia-vs-amd");
    expect(screen.getByText("60% · below baseline")).toBeInTheDocument();
    expect(screen.getByText("9 of 15")).toBeInTheDocument();
    // the eval set has its own page now: Performance links to it
    expect(screen.getByRole("link", { name: "Eval set" })).toHaveAttribute("href", "/account/admin/evals");
    // one run so far: two more before a baseline can be averaged; it can still be used alone
    expect(screen.getByText(/Baseline \(the repo's\)/)).toBeInTheDocument();
    // Signals: the numbers, by source, and the signals evals
    const signals = await screen.findByRole("region", { name: "Signals" });
    expect(within(signals).getByText("15%")).toBeInTheDocument(); // 6 of 40 High or Critical
    expect(within(signals).getByRole("rowheader", { name: "SEC filings" })).toBeInTheDocument();
    expect(within(signals).getByText("1 of 5")).toBeInTheDocument();
    expect(within(signals).getByText("92%")).toBeInTheDocument(); // recall
    expect(within(signals).getByText(/jobs-noise: raised what isn't expected/)).toBeInTheDocument();
    expect(screen.getByText(/Run the evals 2 more times on these cases/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /last 3 runs/ })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Use this run alone" }));
    await waitFor(() => expect(state.calls).toContain("POST /api/admin/evals/baseline"));
    expect(state.role).toBe("admin");
  });

  it("sets the eval baseline from the mean of the last 3 runs", async () => {
    const state = server("admin");
    const base = handler;
    const result = { case: "rittal", ok: true, rivals: 4, claims: 41, uncited: 0, bad_citations: 0, backed_as_written: 0.8,
      corrected: 7, removed: 2, precision: 0.9, judged: 15, seconds: 91, tokens: 120000, error: null };
    const evalRun = (day: number) => ({ at: `2026-12-0${day}T10:00:00Z`, passed: true, problems: [], results: [result], baseline: {} });
    const dist = { median: 86, p95: 120, mean: 90 };
    let posted: unknown = null;
    handler = (url, init) => {
      if (url === "/api/admin/evals/cases") return jsonResponse(200, []);
      if (url === "/api/admin/evals/baseline" && init?.method === "POST") {
        posted = JSON.parse(String(init.body));
        return jsonResponse(200, {});
      }
      if (url === "/api/admin/metrics")
        return jsonResponse(200, {
          reports: { total: 0, last_30_days: 0, seconds: dist, tokens: dist, searches: dist, sources: dist, rivals: dist,
            fact_checked: 0, claims_checked: 0, backed_as_written: 0, corrected: 0, removed: 0, per_day: [], models: {} },
          failures: [], failures_per_day: [], evals: [evalRun(3), evalRun(2), evalRun(1)],
          eval_baseline: { precision: 0.947, backed_as_written: 0.812, source: "repo" },
          monitoring: { reports: 0, claims: 0, precision: null, per_day: [], recent: [] },
          running: 0, waiting: 0, updated_at: "2026-12-03T10:00:00Z",
        });
      return base(url, init);
    };
    await renderAt("/account/admin/performance");
    await userEvent.click(await screen.findByRole("button", { name: "Set the baseline from the last 3 runs" }));
    await waitFor(() => expect(posted).toEqual({ last: 3 }));
    expect(state.role).toBe("admin");
  });

  it("lists every report with the account that created it, filtered by account", async () => {
    const state = server("admin");
    const base = handler;
    const jane = { key: "google:1001", kind: "google", name: "Jane Doe", email: "jane@acme.example" };
    const row = (over: Record<string, unknown>) => ({ id: 2, slug: "nvidia", company: "NVIDIA", sector: "Semiconductors",
      website: "nvidia.com", generated_at: "2026-12-01T09:00:00Z", model: "gpt-6-luna", rivals: ["AMD", "Intel"], sources: 30,
      seconds: 86, tokens: 120000, checked: 40, backed: 35, precision: 0.93, requested_as: "nvidia", created_by: jane,
      created_ip: "198.51.100.4", also_had: 2, current: true, featured: true, ...over });
    const urls: string[] = [];
    let deleted = "";
    const evalCase = (name: string, report_id: number | null) =>
      ({ name, company: name, sector: "s", pages: 20, lookups: 5, report_id, where: "server" });
    handler = (url, init) => {
      if (url === "/api/admin/evals/cases") return jsonResponse(200, [evalCase("nvidia", 2), evalCase("stripe", 9)]);
      if (url === "/api/admin/reports/1" && init?.method === "DELETE") {
        deleted = url;
        return jsonResponse(200, { id: 1, slug: "stripe", was_live: false });
      }
      if (url.startsWith("/api/admin/reports")) {
        urls.push(url);
        const mine = url.includes("account=google%3A1001");
        return jsonResponse(200, {
          total: mine ? 1 : 2, archived: 2, creators: [[jane, 1]],
          reports: mine ? [row({})] : [row({}), row({ id: 1, slug: "stripe", company: "Stripe", created_by: null, also_had: 0, current: false, featured: false })],
        });
      }
      return base(url, init);
    };
    await renderAt("/account/admin/reports");
    const table = await screen.findByRole("table");
    // The version the site serves opens live (its Regenerate, Watch…); "#2" is its snapshot.
    expect(within(table).getByRole("link", { name: "NVIDIA" })).toHaveAttribute("href", "/r/nvidia");
    expect(within(table).getByRole("link", { name: "#2" })).toHaveAttribute("href", "/account/admin/archive/2?company=nvidia");
    expect(within(table).getByRole("link", { name: "Stripe" })).toHaveAttribute("href", "/account/admin/archive/1?company=stripe");
    expect(within(table).getByText("jane@acme.example")).toBeInTheDocument();
    expect(within(table).getByText("+2 others have it")).toBeInTheDocument();
    expect(within(table).getByText("Deleted or unknown")).toBeInTheDocument();
    expect(within(table).getByText("stripe · older version")).toBeInTheDocument();
    expect(within(table).getAllByText("35 of 40")).toHaveLength(2);
    // In the eval set: this very version (NVIDIA #2), or the company from another (Stripe, as #9).
    expect(await within(table).findByText("In evals")).toBeInTheDocument();
    expect(within(table).getByText("In evals as #9")).toBeInTheDocument();
    // Where each was asked for from, and a Delete that asks first (and says what it does to the site).
    expect(within(table).getAllByText("198.51.100.4")).toHaveLength(2);
    await userEvent.click(within(table).getByRole("button", { name: "Delete NVIDIA #2" }));
    expect(within(table).getByRole("group", { name: "Delete NVIDIA #2?" })).toHaveTextContent(
      "It's the version the site serves, so its page stops working and it stops being a public sample.",
    );
    await userEvent.click(within(table).getByRole("button", { name: "Cancel" }));
    const listed = urls.length;
    await userEvent.click(within(table).getByRole("button", { name: "Delete Stripe #1" }));
    await userEvent.click(within(table).getByRole("button", { name: "Yes, delete it" }));
    await waitFor(() => expect(deleted).toBe("/api/admin/reports/1"));
    await waitFor(() => expect(urls.length).toBeGreaterThan(listed)); // the list loads again
    await userEvent.click(within(table).getByRole("button", { name: /Jane Doe/ }));
    await waitFor(() => expect(urls.at(-1)).toContain("account=google%3A1001"));
    expect(await screen.findByText("1 of 2 versions")).toBeInTheDocument();
    expect(state.role).toBe("admin");
  });

  it("shows a server task that's still running after leaving the page and coming back", async () => {
    server("admin");
    const base = handler;
    const tasks = [{ id: "evals_run", title: "Run the report evals", description: "d", command: "c", effect: "costs money", group: "evals", cost: null, params: null }];
    const run = (over: Record<string, unknown>) => ({ id: "r9", task: "evals_run", title: "Run the report evals", status: "running", progress: 45,
      message: "johnson-controls: draft", params: {}, started_at: "2026-12-05T21:15:00Z", finished_at: null, log: ["21:15:00  Started"], result: null,
      has_download: false, ...over });
    let polls = 0;
    handler = (url, init) => {
      if (url === "/api/admin/tasks") return jsonResponse(200, { tasks, runs: [run({}), run({ id: "r8", status: "done", progress: 100 })] });
      if (url === "/api/admin/tasks/r9") {
        polls += 1;
        return jsonResponse(200, polls > 1 ? run({ status: "done", progress: 100, message: "Done in 656 s" }) : run({}));
      }
      return base(url, init);
    };
    await renderAt("/account/admin/tasks");
    // No Run pressed on this visit: the run already going gets its progress bar and log.
    const bar = await screen.findByRole("progressbar", { name: "Run the report evals: progress" });
    expect(screen.getByLabelText("Run the report evals: log")).toHaveTextContent("Started");
    await waitFor(() => expect(bar).toHaveAttribute("aria-valuenow", "100"), { timeout: 4000 });
  });

  it("runs a server task with a progress bar, confirming the ones that cost money", async () => {
    const state = server("admin");
    const base = handler;
    const tasks = [
      { id: "evals_run", title: "Run the report evals", description: "d", command: "docker exec compete-worker-1 python -m evals.run --live", effect: "costs money", group: "evals", cost: "About $0.05 per case.", params: null },
      { id: "archive_summary", title: "Archive summary", description: "d", command: "docker exec compete-worker-1 python -m app.archive summary", effect: "read-only", group: "data", cost: null, params: null },
    ];
    let polls = 0;
    const run = (over: Record<string, unknown>) => ({ id: "r1", task: "evals_run", title: "Run the report evals", status: "running", progress: 40,
      message: "rittal: research", params: {}, started_at: "2026-12-01T10:00:00Z", finished_at: null, log: ["10:00:01  Started"], result: null, has_download: false, ...over });
    handler = (url, init) => {
      state.calls.push(`${init?.method ?? "GET"} ${url}`);
      if (url === "/api/admin/tasks" && init?.method === "POST") return jsonResponse(202, run({ status: "queued", progress: 0 }));
      if (url === "/api/admin/tasks") return jsonResponse(200, { tasks, runs: [] });
      if (url === "/api/admin/tasks/r1") {
        polls += 1;
        return jsonResponse(200, polls > 1 ? run({ status: "done", progress: 100, message: "Done in 91 s" }) : run({}));
      }
      return base(url, init);
    };
    await renderAt("/account/admin/tasks");
    expect(await screen.findByText(/These run on the production server/)).toBeInTheDocument();
    expect(screen.getByText("docker exec compete-worker-1 python -m evals.run --live")).toBeInTheDocument();
    // Grouped by what they're for (a group with no tasks isn't shown), each card marked with its effect.
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent?.replace(/\d+$/, ""))).toEqual(
      expect.arrayContaining(["Evals", "Data and Maintenance"]),
    );
    expect(screen.queryByRole("region", { name: /^Backups/ })).not.toBeInTheDocument();
    const data = screen.getByRole("region", { name: /^Data and Maintenance/ });
    expect(within(data).getByText("Archive Summary")).toBeInTheDocument();
    expect(within(data).getByText("Read-only")).toBeInTheDocument();
    expect(within(data).queryByText("Run the report evals")).not.toBeInTheDocument();
    const paid = screen.getByRole("region", { name: /^Evals/ });
    expect(within(paid).getByText("Costs money")).toBeInTheDocument();
    await userEvent.click(within(paid).getByRole("button", { name: "Run" }));
    expect(state.calls).not.toContain("POST /api/admin/tasks"); // costs money: asks first
    await userEvent.click(screen.getByRole("button", { name: "Yes, run it and spend the credit" }));
    await waitFor(() => expect(state.calls).toContain("POST /api/admin/tasks"));
    const bar = await screen.findByRole("progressbar", { name: "Run the report evals: progress" });
    await waitFor(() => expect(bar).toHaveAttribute("aria-valuenow", "100"), { timeout: 4000 });
    expect(screen.getByLabelText("Run the report evals: log")).toHaveTextContent("Started");
  });

  it("lets the admin set an account's custom terms", async () => {
    const state = server("admin");
    let sent: unknown = null;
    const base = handler;
    handler = (url, init) => {
      if (url === "/api/admin/accounts/google%3A1001/terms") {
        state.calls.push(`${init?.method ?? "GET"} ${url}`);
        if (init?.method === "PUT") sent = JSON.parse(String(init.body));
        return jsonResponse(200, sent ?? { credits: null, seats: null, watches: null, rivals: null });
      }
      return base(url, init);
    };
    await renderAt("/account/admin/users");
    await userEvent.click(await screen.findByRole("button", { name: "Show details for Jane Doe" }));
    await userEvent.click((await screen.findAllByRole("button", { name: "Custom terms" }))[0]!);
    await userEvent.type(await screen.findByLabelText("Credits a month for jane@contoso.example"), "unlimited");
    await userEvent.type(screen.getByLabelText("Rivals per report for jane@contoso.example"), "8");
    await userEvent.click(screen.getByRole("button", { name: "Save terms" }));
    await waitFor(() => expect(sent).toEqual({ credits: "unlimited", seats: null, watches: null, rivals: 8 }));
    expect(await screen.findByText("Saved.")).toBeInTheDocument();
  });

  it("shows the admin every user with their IPs, searchable and sortable", async () => {
    server("admin");
    await renderAt("/account/admin/users");
    const table = await screen.findByRole("table");
    const rows = () => within(table).getAllByRole("row").slice(1).map((r) => r.textContent ?? "");
    expect(rows()[0]).toContain("Jane Doe"); // most recently seen first
    expect(rows()[0]).toContain("192.0.2.50");
    expect(rows()[0]).toContain("2 IPs");
    expect(rows()[0]).toContain("Chrome on macOS");

    // a row opens to every IP and the account's figures
    await userEvent.click(screen.getByRole("button", { name: "Show details for Jane Doe" }));
    expect(screen.getByText("198.51.100.23")).toBeInTheDocument();
    expect(screen.getByText("300 of 3,000 credits this month")).toBeInTheDocument();
    expect(screen.getByText("Before the log's oldest entry")).toBeInTheDocument();

    // search by IP (on the server, once typing pauses)
    await userEvent.type(screen.getByLabelText("Search users"), "203.0.113");
    await waitFor(() => expect(rows()).toHaveLength(1));
    expect(rows()[0]).toContain("Sam Lee");
    await userEvent.clear(screen.getByLabelText("Search users"));
    await waitFor(() => expect(rows().length).toBeGreaterThan(1));

    // sort by name
    await userEvent.click(screen.getByRole("button", { name: /^User/ }));
    expect(rows()[0]).toContain("Jane Doe");
    await userEvent.click(screen.getByRole("button", { name: /^User/ }));
    expect(rows()[0]).toContain("Sam Lee");
  });

  it("lets the admin give an account a plan", async () => {
    const state = server("admin");
    const router = await renderAt("/account/admin/accounts"); // the old address: Accounts is part of Users now
    await waitFor(() => expect(router.state.location.pathname).toBe("/account/admin/users"));
    await userEvent.click(await screen.findByRole("button", { name: "Show details for Jane Doe" }));
    const picker = await screen.findByLabelText("Plan for jane@contoso.example");
    expect(picker).toHaveValue("starter");
    await userEvent.selectOptions(picker, "team");
    await waitFor(() => expect(state.calls).toContain("PUT /api/admin/accounts/google%3A1001/plan"));

    // An account paying through Stripe can be given a plan too.
    await userEvent.click(screen.getByRole("button", { name: "Show details for Sam Lee" }));
    const paying = await screen.findByLabelText("Plan for sam@fabrikam.example");
    expect(paying).toHaveValue("pro");
    expect(paying.parentElement).toHaveTextContent("Stripe");
    await userEvent.selectOptions(paying, "enterprise");
    await waitFor(() => expect(state.calls).toContain("PUT /api/admin/accounts/email%3Ae1/plan"));
  });
});

describe("Signing up and in", () => {
  /** Signed out, with Google and email sign-in set up. */
  const signedOut = () => {
    handler = (url) => {
      if (url === "/api/access") return jsonResponse(200, { required: true, granted: false, role: null, google: true, email: true, identity: null });
      if (url === "/api/reports") return jsonResponse(200, { featured: sampleList.featured, recent: [] });
      return jsonResponse(401, { detail: "Sign in to continue." });
    };
  };

  it("opens the sign-up page from Get Started, with Google and an email account", async () => {
    signedOut();
    const router = await renderAt("/");
    await userEvent.click((await screen.findAllByRole("link", { name: /^Get Started/ })).at(0)!);
    await waitFor(() => expect(router.state.location.pathname).toBe("/signup"));
    expect(await screen.findByRole("heading", { level: 1, name: "Get Started" })).toBeInTheDocument();
    expect(document.title).toBe("Get Started · Compete");
    expect(screen.getByRole("link", { name: "Continue with Google" })).toHaveAttribute("href", "/api/access/google?next=%2F");
    expect(screen.getByRole("button", { name: "Create account", pressed: true })).toBeInTheDocument();
    expect(screen.getByLabelText("Name")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Sign In" })).toHaveAttribute("href", "/login");
    expect(screen.queryByText(/guest|access code/i)).not.toBeInTheDocument();
  });

  it("shows who is signed in", async () => {
    handler = (url) =>
      url === "/api/access"
        ? jsonResponse(200, { required: true, granted: true, role: "visitor", google: true, identity: { kind: "google", name: "Jane Doe", email: "jane@contoso.example" } })
        : url === "/api/reports"
          ? jsonResponse(200, sampleList)
          : jsonResponse(404, { detail: "Not found." });
    await renderAt("/");
    expect(await screen.findByText("jane@contoso.example")).toBeInTheDocument();
    expect(screen.getByTitle(/Signed in with Google as Jane Doe/)).toHaveTextContent("Signed in as jane@contoso.example");
  });

  it("explains a cancelled Google sign-in and tidies the address", async () => {
    signedOut();
    const router = await renderAt("/login?google=cancelled");
    expect(await screen.findByRole("alert")).toHaveTextContent("Google sign-in was cancelled. Try again.");
    expect(router.state.location.search).toBe("");
  });

  it("explains a failed Google sign-in", async () => {
    signedOut();
    await renderAt("/login?google=error");
    expect(await screen.findByRole("alert")).toHaveTextContent("Google sign-in didn't work. Try again.");
  });
});

describe("Email accounts", () => {
  /** Signed out; email accounts set up (Google optional). Jane has an account; every emailed
   * code is 123456. */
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
        return jsonResponse(200, {
          required: true, granted: state.identity !== null, role: state.identity ? "visitor" : null, google: opts.google ?? false, email: true,
          identity: state.identity,
        });
      if (url === "/api/access/account/login")
        return body.email === "jane@acme.example" && body.password === state.password
          ? signIn("Jane Doe", body.email)
          : jsonResponse(400, { detail: "That email and password don't match. Check them, or reset your password." });
      if (url === "/api/access/account/register")
        return body.password === "password123456!"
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
    const router = await renderAt("/login");
    await screen.findByRole("heading", { name: "Sign In" });
    expect(screen.queryByRole("link", { name: "Continue with Google" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create account" })).not.toBeInTheDocument(); // that's on /signup

    const email = screen.getByLabelText("Email");
    const password = screen.getByLabelText("Password");
    expect(email).toHaveAttribute("autocomplete", "username");
    expect(password).toHaveAttribute("autocomplete", "current-password");
    expect(password).toHaveAttribute("type", "password");

    await userEvent.type(email, "jane@acme.example");
    await userEvent.type(password, "wrong password");
    const submit = () => screen.getByRole("button", { name: "Sign in" });
    expect(submit()).toHaveAttribute("type", "submit");
    await userEvent.click(submit());
    expect(await screen.findByText(/don't match/)).toHaveAttribute("role", "alert");

    await userEvent.clear(password);
    await userEvent.type(password, "correct horse battery");
    await userEvent.click(submit());
    expect(await screen.findByTitle("Signed in with email as jane@acme.example")).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/");
    expect(calls(state, "login").at(-1)?.body).toEqual({ email: "jane@acme.example", password: "correct horse battery" });
  });

  it("checks the log-in fields before sending them", async () => {
    const state = server();
    await renderAt("/login");
    await screen.findByRole("heading", { name: "Sign In" });
    const email = screen.getByLabelText("Email");
    const password = screen.getByLabelText("Password");

    // Sending an empty form says what each field needs, and moves to the first.
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(screen.getByText("Enter your email address.")).toBeInTheDocument();
    expect(screen.getByText("Enter your password.")).toBeInTheDocument();
    expect(email).toHaveFocus();
    expect(email).toHaveAttribute("aria-invalid", "true");
    expect(email).toHaveAccessibleDescription("Enter your email address.");

    // The message follows the typing, and goes once the field is right.
    await userEvent.type(email, "jane");
    expect(screen.getByText("Enter an email address, like jane@example.com.")).toBeInTheDocument();
    await userEvent.type(email, "@acme.example");
    expect(screen.queryByText(/Enter an email address/)).not.toBeInTheDocument();
    expect(email).not.toHaveAttribute("aria-invalid");
    expect(calls(state, "login")).toHaveLength(0);

    await userEvent.type(password, "correct horse battery");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByTitle("Signed in with email as jane@acme.example")).toBeInTheDocument();
  });

  it("checks a field when it's left, but not when it's only tabbed past", async () => {
    server();
    await renderAt("/signup");
    await screen.findByRole("heading", { name: "Get Started" });
    await userEvent.click(screen.getByLabelText("Name"));
    await userEvent.tab(); // past Name, still empty
    expect(screen.queryByText("Enter your name.")).not.toBeInTheDocument();

    await userEvent.type(screen.getByLabelText("Email"), "sam@acme");
    await userEvent.tab();
    expect(screen.getByText("Enter an email address, like jane@example.com.")).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText("Password"), "sam");
    await userEvent.tab();
    expect(screen.getByText("Use at least 8 characters.")).toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText("Password"));
    await userEvent.type(screen.getByLabelText("Password"), "aaaaaaaaaa");
    expect(screen.getByText(/too easy to guess/)).toBeInTheDocument();
  });

  it("ticks off the password rules while the password is typed", async () => {
    server();
    await renderAt("/signup");
    await screen.findByRole("heading", { name: "Get Started" });
    const rules = screen.getByRole("list", { name: "Password requirements" });
    const rule = (name: RegExp) => within(rules).getByText(name).closest("li")!;
    const done = (name: RegExp) => expect(rule(name)).toHaveTextContent("(done)");
    const notYet = (name: RegExp) => expect(rule(name)).toHaveTextContent("(not yet)");
    expect(screen.getByLabelText("Password")).toHaveAccessibleDescription(/At least 8 characters/);

    // Nothing is ticked before anything is typed.
    for (const name of [/At least 8/, /different/, /special/, /email/, /match/]) notYet(name);

    await userEvent.type(screen.getByLabelText("Email"), "sam@acme.example");
    await userEvent.type(screen.getByLabelText("Password"), "aaaa");
    notYet(/At least 8/);
    notYet(/different/);
    notYet(/special/);
    done(/email/);

    await userEvent.clear(screen.getByLabelText("Password"));
    await userEvent.type(screen.getByLabelText("Password"), "sam");
    notYet(/email/); // the part before the @
    await userEvent.type(screen.getByLabelText("Password"), "my secret");
    done(/At least 8/);
    done(/different/);
    done(/email/);
    notYet(/special/); // a space isn't one
    await userEvent.type(screen.getByLabelText("Password"), "!");
    done(/special/);
    notYet(/match/);

    await userEvent.type(screen.getByLabelText("Retype password"), "sammy secret!!");
    notYet(/match/);
    await userEvent.type(screen.getByLabelText("Retype password"), "{Backspace}");
    done(/match/); // "sammy secret!" both times
  });

  it("puts Google below the form on the sign-up page", async () => {
    server({ google: true });
    await renderAt("/signup");
    const google = await screen.findByRole("link", { name: "Continue with Google" });
    const form = screen.getByLabelText("Name").closest("form")!;
    expect(form.compareDocumentPosition(google) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("shows and hides the password", async () => {
    server();
    await renderAt("/login");
    const password = await screen.findByLabelText("Password");
    await userEvent.click(screen.getByRole("button", { name: "Show password" }));
    expect(password).toHaveAttribute("type", "text");
    await userEvent.click(screen.getByRole("button", { name: "Hide password" }));
    expect(password).toHaveAttribute("type", "password");
  });

  it("creates an account and confirms the email address with a code", async () => {
    const state = server({ google: true });
    await renderAt("/signup");
    await screen.findByRole("heading", { name: "Get Started" });
    expect(screen.getByRole("link", { name: "Continue with Google" })).toBeInTheDocument();

    // Signing up starts on "Create account"; "Sign in" is beside it for anyone who already has one.
    expect(screen.getByRole("button", { name: "Create account", pressed: true })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in", pressed: false })).toBeInTheDocument();
    const create = () => screen.getAllByRole("button", { name: "Create account" }).at(-1)!;
    await userEvent.type(screen.getByLabelText("Name"), "Sam Lee");
    await userEvent.type(screen.getByLabelText("Email"), "Sam@Acme.example");
    expect(screen.getByLabelText("Email")).toHaveAttribute("autocomplete", "email");
    expect(screen.getByLabelText("Password")).toHaveAttribute("autocomplete", "new-password");
    expect(screen.getByText(/At least 8 characters/)).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText("Password"), "short");
    await userEvent.click(create());
    expect(screen.getByText("Use at least 8 characters.")).toBeInTheDocument(); // too short to send
    expect(screen.getByLabelText("Password")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText("Password")).toHaveFocus();
    expect(calls(state, "register")).toHaveLength(0);

    await userEvent.clear(screen.getByLabelText("Password"));
    await userEvent.type(screen.getByLabelText("Password"), "password123456!");
    await userEvent.type(screen.getByLabelText("Retype password"), "password12345"); // a typo
    await userEvent.click(create());
    expect(screen.getByText("The passwords don't match.")).toBeInTheDocument();
    expect(screen.getByLabelText("Retype password")).toHaveFocus();
    expect(calls(state, "register")).toHaveLength(0);
    await userEvent.type(screen.getByLabelText("Retype password"), "6!");
    await userEvent.click(create());
    expect(await screen.findByText(/appeared in a data breach/)).toHaveAttribute("role", "alert");

    await userEvent.clear(screen.getByLabelText("Password"));
    await userEvent.type(screen.getByLabelText("Password"), "tangerine submarine 42!");
    await userEvent.clear(screen.getByLabelText("Retype password"));
    await userEvent.type(screen.getByLabelText("Retype password"), "tangerine submarine 42!");
    await userEvent.click(create());
    expect(await screen.findByRole("heading", { name: "Confirm Your Email" })).toBeInTheDocument();
    expect(screen.getByText("sam@acme.example")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Send a new code in \d+s/ })).toBeDisabled();
    expect(calls(state, "register").at(-1)?.body).toEqual({ name: "Sam Lee", email: "Sam@Acme.example", password: "tangerine submarine 42!" });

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
    await renderAt("/login");
    await userEvent.click(await screen.findByRole("button", { name: "Forgot password?" }));
    expect(screen.getByRole("heading", { name: "Reset Your Password" })).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Email"), "jane@acme.example");
    await userEvent.click(screen.getByRole("button", { name: "Email me a reset code" }));

    expect(await screen.findByRole("heading", { name: "Set a New Password" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Set password and sign in" }));
    expect(screen.getByText("Enter the 6-digit code from the email.")).toBeInTheDocument();
    expect(screen.getByText("Enter a password.")).toBeInTheDocument();
    expect(calls(state, "reset/finish")).toHaveLength(0);
    await userEvent.type(screen.getByLabelText("Code"), "123456");
    expect(screen.getByLabelText("New password")).toHaveAttribute("autocomplete", "new-password");
    await userEvent.type(screen.getByLabelText("New password"), "a brand new passphrase!");
    await userEvent.type(screen.getByLabelText("Retype new password"), "a brand new passphrase!");
    await userEvent.click(screen.getByRole("button", { name: "Set password and sign in" }));
    expect(await screen.findByTitle("Signed in with email as jane@acme.example")).toBeInTheDocument();
    expect(calls(state, "reset/finish").at(-1)?.body).toEqual({
      email: "jane@acme.example",
      code: "123456",
      password: "a brand new passphrase!",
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
  const server = (opts: { archive?: boolean; cases?: unknown[]; going?: boolean; live?: string } = {}) => {
    const calls: string[] = [];
    let polls = 0;
    handler = (url, init) => {
      calls.push(`${init?.method && init.method !== "GET" ? `${init.method} ` : ""}${url}`);
      if (url === "/api/admin/evals/cases") return jsonResponse(200, opts.cases ?? []);
      const run = { id: "r1", task: "evals_add", title: "Add to evals", params: { report_ids: [2] }, started_at: "2026-12-01T10:00:00Z",
        finished_at: null, log: [], result: null, has_download: false };
      if (url === "/api/admin/tasks" && init?.method === "POST") return jsonResponse(202, { ...run, status: "queued", progress: 0, message: "" });
      if (url === "/api/admin/tasks")
        return jsonResponse(200, { tasks: [], runs: opts.going ? [{ ...run, status: "running", progress: 30, message: "" }] : [] });
      if (url === "/api/admin/tasks/r1") {
        polls += 1;
        return jsonResponse(200, polls > 1 ? { ...run, status: "done", progress: 100, message: "Done" } : { ...run, status: "running", progress: 30, message: "nvidia: recording its lookups" });
      }
      if (url === "/api/access") return jsonResponse(200, { required: true, granted: true, role: "admin", google: false, identity: null });
      if (url === "/api/admin/archive/companies")
        return opts.archive === false ? jsonResponse(404, { detail: "The report archive isn't set up here (ARCHIVE_PATH)." }) : jsonResponse(200, companies);
      if (url === "/api/admin/archive/companies/nvidia") return jsonResponse(200, history);
      if (url === "/api/admin/archive/reports/2") return jsonResponse(200, { ...sampleReport, company: "NVIDIA", generated_at: "2026-11-09T09:00:00Z" });
      if (url === "/api/reports/nvidia")  // the live report, when the site serves one (`live`: its generation time)
        return opts.live ? jsonResponse(200, { ...sampleReport, slug: "nvidia", generated_at: opts.live }) : jsonResponse(404, { detail: "Not found" });
      if (url === "/api/admin/reports/2" && init?.method === "DELETE") return jsonResponse(200, { id: 2, slug: "nvidia", was_live: false });
      if (url === "/api/admin/reports/2")
        return jsonResponse(200, { id: 2, slug: "nvidia", company: "NVIDIA", sector: "Semiconductors", website: "nvidia.com",
          generated_at: "2026-11-09T09:00:00Z", model: "gpt-6-luna", rivals: [], sources: 10, seconds: 90, tokens: 1000, checked: null,
          backed: null, precision: null, requested_as: null, also_had: 0, current: false, featured: false, created_ip: "203.0.113.9",
          created_by: { key: "google:1", kind: "google", name: "Jane Doe", email: "jane@acme.example" } });
      if (url.startsWith("/api/admin/")) return jsonResponse(200, url.endsWith("/log") || url.endsWith("/accounts") || url.endsWith("/plan-requests") || url.endsWith("/keys") ? [] : {});
      return jsonResponse(200, sampleList);
    };
    return calls;
  };

  const stepper = () => screen.findByRole("group", { name: "Versions" });

  it("steps through a company's versions in order", async () => {
    server();
    const router = await renderAt("/account/admin/reports/by-company");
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
    expect(within(card).getByRole("link", { name: /Open full report/ })).toHaveAttribute("href", "/account/admin/archive/2?company=nvidia");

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
    await renderAt("/account/admin/reports/by-company");
    await stepper();
    await userEvent.type(screen.getByLabelText("Find a company"), "strip");
    const list = screen.getByRole("list", { name: "Companies" });
    expect(within(list).getAllByRole("button")).toHaveLength(1);
    expect(within(list).getByRole("button", { name: /^Stripe/ })).toBeInTheDocument();
  });

  it("opens an archived version in full, marked as archived", async () => {
    server();
    await renderAt("/account/admin/archive/2?company=nvidia");
    expect(await screen.findByRole("note")).toHaveTextContent("Archived version · Version 2 of 3");
    expect(screen.getByRole("link", { name: /Older · / })).toHaveAttribute("href", "/account/admin/archive/1?company=nvidia");
    expect(screen.getByRole("link", { name: /Newer · / })).toHaveAttribute("href", "/account/admin/archive/3?company=nvidia");
    expect(screen.getByRole("link", { name: "Report history" })).toHaveAttribute("href", "/account/admin/reports/by-company?company=nvidia&v=2");
    expect(screen.getAllByRole("button", { name: "Save as PDF" }).length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: /Copy link/ })).not.toBeInTheDocument(); // live-only actions are gone
    expect(screen.queryByRole("button", { name: /Regenerate/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /current report|version the site serves/ })).not.toBeInTheDocument(); // none live
  });

  it("links an archived version to the live report, where its actions are", async () => {
    server({ live: "2026-11-20T09:00:00Z" });
    await renderAt("/account/admin/archive/2?company=nvidia");
    expect(await screen.findByRole("link", { name: "Open the current report →" })).toHaveAttribute("href", "/r/nvidia");
    cleanup();
    server({ live: "2026-11-09T09:00:00.000Z" }); // this very version is the one served
    await renderAt("/account/admin/archive/2?company=nvidia");
    expect(await screen.findByRole("link", { name: /This is the version the site serves/ })).toHaveAttribute("href", "/r/nvidia");
  });

  it("adds an archived version to the eval set, asking first since it costs money", async () => {
    const calls = server();
    await renderAt("/account/admin/archive/2?company=nvidia");
    const bar = await screen.findByRole("region", { name: "Eval set" });
    expect(bar).toHaveTextContent("Not in the eval set.");
    await userEvent.click(within(bar).getByRole("button", { name: "Add to evals" }));
    expect(calls).not.toContain("POST /api/admin/tasks");
    expect(bar).toHaveTextContent("About $0.35");
    await userEvent.click(within(bar).getByRole("button", { name: "Yes, add it" }));
    await waitFor(() => expect(calls).toContain("POST /api/admin/tasks"));
    expect(await within(bar).findByText(/Added\. The next eval run includes it/, {}, { timeout: 4000 })).toBeInTheDocument();
    expect(within(bar).getByRole("link", { name: "Server tasks" })).toHaveAttribute("href", "/account/admin/tasks");
  });

  it("says who created a version, when and from where, and deletes it after asking", async () => {
    const calls = server();
    const router = await renderAt("/account/admin/archive/2?company=nvidia");
    const bar = await screen.findByRole("region", { name: "This version" });
    expect(bar).toHaveTextContent("Jane Doe (jane@acme.example)");
    expect(bar).toHaveTextContent("203.0.113.9");
    expect(bar).toHaveTextContent("2026"); // when, with the time
    await userEvent.click(within(bar).getByRole("button", { name: "Delete NVIDIA #2" }));
    expect(calls).not.toContain("DELETE /api/admin/reports/2");
    await userEvent.click(within(bar).getByRole("button", { name: "Yes, delete it" }));
    await waitFor(() => expect(calls).toContain("DELETE /api/admin/reports/2"));
    await waitFor(() => expect(router.state.location.pathname).toBe("/account/admin/reports"));
  });

  it("shows adding a version that's still going after leaving the page and coming back", async () => {
    const calls = server({ going: true });
    await renderAt("/account/admin/archive/2?company=nvidia");
    const bar = await screen.findByRole("region", { name: "Eval set" });
    // Nothing pressed on this visit: the run started earlier is found and followed to the end.
    expect(await within(bar).findByRole("progressbar")).toBeInTheDocument();
    expect(await within(bar).findByText(/Added\. The next eval run includes it/, {}, { timeout: 4000 })).toBeInTheDocument();
    expect(calls).not.toContain("POST /api/admin/tasks");
  });

  it("says when a version, or another version of its company, is in the eval set", async () => {
    const evalCase = (report_id: number) => ({ name: sampleReport.slug, company: "NVIDIA", sector: "Semiconductors", pages: 30, lookups: 12, report_id, where: "server" });
    server({ cases: [evalCase(2)] });
    await renderAt("/account/admin/archive/2?company=nvidia");
    const bar = await screen.findByRole("region", { name: "Eval set" });
    await waitFor(() => expect(bar).toHaveTextContent("This version is in the eval set"));
    expect(bar).toHaveTextContent("30 pages, 12 lookups saved · added here");
    expect(within(bar).queryByRole("button")).not.toBeInTheDocument();
    cleanup();

    server({ cases: [evalCase(1)] });
    await renderAt("/account/admin/archive/2?company=nvidia");
    const other = await screen.findByRole("region", { name: "Eval set" });
    await waitFor(() => expect(other).toHaveTextContent("NVIDIA is in the eval set from version #1."));
    expect(within(other).getByRole("button", { name: "Replace with this version" })).toBeInTheDocument();
  });

  it("explains when there's no archive", async () => {
    server({ archive: false });
    await renderAt("/account/admin/reports/by-company");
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
    expect(await screen.findByRole("heading", { level: 1, name: "Report History" })).toBeInTheDocument();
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

  it("links a report to its version history", async () => {
    server();
    await renderAt(`/r/${sampleReport.slug}`);
    expect(await screen.findByRole("link", { name: "Version history" })).toHaveAttribute("href", `/history?company=${sampleReport.slug}`);
  });

  it("sends the admin to the full history", async () => {
    server("admin");
    await renderAt(`/r/${sampleReport.slug}`);
    expect(await screen.findByRole("link", { name: "Version history" })).toHaveAttribute("href", `/account/admin/reports/by-company?company=${sampleReport.slug}`);
  });
});

describe("Get Started and Sign In", () => {
  const signedOut = (
    accounts: { google: boolean; email: boolean; logins?: boolean } = { google: true, email: true },
    featured = sampleList.featured,
  ) => {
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
      if (url === "/api/reports") return jsonResponse(200, signedIn ? sampleList : { featured, recent: [] });
      return signedIn ? jsonResponse(200, sampleList) : jsonResponse(401, { detail: "Sign in to continue." });
    };
    return calls;
  };

  it("offers Get Started and Sign In on the landing page, and no access code", async () => {
    signedOut();
    await renderAt("/");
    expect((await screen.findAllByRole("link", { name: /^Get Started/ })).at(0)!).toHaveAttribute("href", "/signup");
    expect(screen.getAllByRole("link", { name: "Sign In" }).at(0)!).toHaveAttribute("href", "/login");
    expect(screen.queryByLabelText("Access code")).not.toBeInTheDocument();
    expect(screen.queryByText(/invite|Have a code\?/)).not.toBeInTheDocument();
  });

  it("shows what happens after the report: signals, the Monday brief and the alerts", async () => {
    signedOut();
    await renderAt("/");
    const section = (await screen.findByRole("heading", { name: "It Keeps Watching, So You Don't Have To." })).closest(
      "section",
    )!;
    const inside = within(section);
    for (const source of ["SEC filings", "Job boards", "App Store", "GitHub", "News", "Pricing page", "Research"]) {
      expect(inside.getByText(source)).toBeInTheDocument();
    }
    expect(inside.getByText("Act on it")).toBeInTheDocument();
    expect(inside.getByText("The Monday Brief")).toBeInTheDocument();
    expect(inside.getByText("Example")).toBeInTheDocument(); // the brief is labelled as an illustration
    expect(inside.getByRole("heading", { name: "Slack, Straight Away" })).toBeInTheDocument();
    expect(inside.getByRole("link", { name: /See what each plan tracks/ })).toHaveAttribute("href", "/pricing");
  });

  it("keeps your saved theme on the landing page, with a control to switch it", async () => {
    signedOut();
    localStorage.setItem("theme", "dark");
    document.documentElement.dataset.theme = "dark"; // as public/theme.js does on load
    await renderAt("/");
    await screen.findAllByRole("link", { name: /^Get Started/ });
    expect(document.documentElement.dataset.theme).toBe("dark");
    await userEvent.click(within(screen.getByRole("banner")).getByRole("button", { name: "Switch to sunset theme" }));
    expect(document.documentElement.dataset.theme).toBe("sunset");
    expect(localStorage.getItem("theme")).toBe("sunset");
    localStorage.removeItem("theme");
    delete document.documentElement.dataset.theme;
  });

  it("logs an existing account in", async () => {
    const calls = signedOut();
    const router = await renderAt("/login");
    expect(await screen.findByRole("heading", { level: 1, name: "Sign In" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Continue with Google/ })).toHaveAttribute("href", "/api/access/google?next=%2F");
    expect(screen.queryByRole("button", { name: "Create account" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Get Started" })).toHaveAttribute("href", "/signup");

    await userEvent.type(screen.getByLabelText("Email"), "jane@acme.example");
    await userEvent.type(screen.getByLabelText("Password"), "a long enough password");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/"));
    expect(calls).toContain("POST /api/access/account/login");
    expect(await screen.findByText("jane@acme.example")).toBeInTheDocument();
  });

  it("signs in on the landing page itself, without going to the Sign In page", async () => {
    const calls = signedOut();
    const router = await renderAt("/");
    const form = await screen.findByRole("region", { name: "Already Have an Account? Sign In" }, { timeout: 5000 });
    expect(within(form).getByRole("link", { name: /Continue with Google/ })).toHaveAttribute(
      "href",
      "/api/access/google?next=%2F",
    );
    await userEvent.type(within(form).getByLabelText("Email"), "jane@acme.example");
    await userEvent.type(within(form).getByLabelText("Password"), "a long enough password");
    await userEvent.click(within(form).getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("jane@acme.example")).toBeInTheDocument(); // in the app, signed in
    expect(router.state.location.pathname).toBe("/");
    expect(calls).toContain("POST /api/access/account/login");
    expect(calls).not.toContain("GET /login");
  });

  it("replays how a real report was made beside the radar, with that report's own numbers", async () => {
    // the replayed report is a public sample: the replay links to it
    signedOut(undefined, [...sampleList.featured, { ...sampleList.featured[0]!, slug: "anthropic-pbc", company: "Anthropic PBC" }]);
    await renderAt("/");
    expect(await screen.findByText("How a report is made")).toBeInTheDocument();
    // what a screen reader gets: the run in one sentence (the animated steps are hidden from it)
    expect(
      screen.getByText(/The Anthropic report took 121 seconds: a planner read anthropic.com and picked 4 rivals; 5 researcher agents ran 21 web searches/),
    ).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: /Read the Anthropic report/ })).toHaveAttribute("href", "/r/anthropic-pbc");
  });

  it("doesn't link the replay to its report once that report isn't a public sample", async () => {
    // a signed-out reader would be sent straight back to the landing page
    signedOut(undefined, sampleList.featured.filter((r) => r.slug !== "anthropic-pbc"));
    await renderAt("/");
    expect(await screen.findByText("How a report is made")).toBeInTheDocument();
    await screen.findByRole("region", { name: /^Read a Sample Report/ }); // the samples have loaded
    expect(screen.queryByRole("link", { name: /Read the Anthropic report/ })).not.toBeInTheDocument();
  });

  it("shows no sign-in form on the landing page when no sign-in is set up", async () => {
    signedOut({ google: false, email: false });
    await renderAt("/");
    await screen.findAllByRole("link", { name: /^Get Started/ });
    expect(screen.queryByRole("region", { name: "Already Have an Account? Sign In" })).not.toBeInTheDocument();
  });

  it("goes back to the landing page on signing out, from any page", async () => {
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
      if (url === `/api/reports/${sampleReport.slug}`) return jsonResponse(200, sampleReport); // a sample: open to all
      if (url === "/api/reports") return jsonResponse(200, signedIn ? sampleList : { featured: sampleList.featured, recent: [] });
      return signedIn ? jsonResponse(200, sampleList) : jsonResponse(401, { detail: "Sign in to continue." });
    };
    // On a sample report, which a visitor may also read: signing out still leaves it for the landing page.
    const router = await renderAt(`/r/${sampleReport.slug}`);
    await screen.findByRole("heading", { level: 1, name: sampleReport.company });
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/"));
    // the landing page (its sign-in form is only there), not the sample report a visitor may read;
    // it loads on demand, which takes a while on a slow CI machine
    expect(
      await screen.findByRole("region", { name: "Already Have an Account? Sign In" }, { timeout: 5000 }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("heading", { level: 1, name: sampleReport.company })).not.toBeInTheDocument();
  });

  it("says so when signing out fails, and stays signed in", async () => {
    handler = (url) => {
      if (url === "/api/access/logout") return jsonResponse(500, { detail: "Something broke." });
      if (url === "/api/access")
        return jsonResponse(200, {
          required: true, granted: true, role: "visitor", google: true, email: true,
          identity: { kind: "email", name: "Jane Doe", email: "jane@acme.example" },
        });
      return jsonResponse(200, sampleList);
    };
    const router = await renderAt("/");
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(await screen.findByText("Couldn't sign out. Try again.")).toHaveAttribute("role", "alert");
    expect(router.state.location.pathname).toBe("/");
    expect(screen.getByRole("button", { name: "Sign out" })).toBeEnabled(); // try again
  });

  it("still offers Google and email on Sign In after signing out", async () => {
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
      return signedIn ? jsonResponse(200, sampleList) : jsonResponse(401, { detail: "Sign in to continue." });
    };
    const router = await renderAt("/");
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    await screen.findAllByRole("link", { name: /^Get Started/ });
    await router.navigate("/login");
    // the Sign In page itself: the landing page has a Google button and an email form too
    await screen.findByRole("heading", { level: 1, name: "Sign In" }, { timeout: 5000 });
    expect(screen.getByRole("link", { name: /Continue with Google/ })).toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toBeInTheDocument();
  });

  it("offers only the sign-ins that are set up", async () => {
    signedOut({ google: false, email: true });
    await renderAt("/signup");
    await screen.findByRole("heading", { level: 1, name: "Get Started" });
    expect(screen.queryByRole("link", { name: /Continue with Google/ })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toBeInTheDocument();
  });

  it("says the site is in beta in place of the sign-in form while sign-ins are paused", async () => {
    signedOut({ google: true, email: true, logins: false });
    await renderAt("/");
    const beta = await screen.findByRole("region", { name: "This Site Is in Beta" });
    expect(beta).toHaveTextContent("paused");
    expect(screen.queryByRole("region", { name: "Already Have an Account? Sign In" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Continue with Google/ })).not.toBeInTheDocument();
    cleanup();

    // Get Started says so too, with no sign-up form
    await renderAt("/signup");
    expect(await screen.findByRole("region", { name: "This Site Is in Beta" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
    expect(screen.queryByText(/By creating an account/)).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Sign In" })).not.toBeInTheDocument(); // /login is left unlinked
    expect(screen.getByRole("link", { name: "Back to the home page" })).toHaveAttribute("href", "/");
    cleanup();

    // /login keeps its form, for the admin, with a note
    await renderAt("/login");
    expect(await screen.findByText(/only the admin can sign in/)).toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toBeInTheDocument();
  });

  it("sends the free plan's Get Started to sign-up, the way to sign in too", async () => {
    signedOut();
    const router = await renderAt("/pricing");
    const header = await screen.findByRole("banner");
    expect(within(header).queryByRole("link", { name: "Sign In" })).not.toBeInTheDocument(); // on /signup instead
    expect(within(header).getByRole("link", { name: "Get Started" })).toHaveAttribute("href", "/signup");
    await userEvent.click(screen.getAllByRole("button", { name: "Get Started: Starter plan" }).at(0)!);
    await waitFor(() => expect(router.state.location.pathname).toBe("/signup"));
    expect(await screen.findByRole("link", { name: "Sign In" })).toHaveAttribute("href", "/login");
  });
});

describe("Plans, billing and your account", () => {
  const account = (over: Record<string, unknown> = {}) => ({
    account: "google:jane", kind: "google",
    plan: { plan: "starter", status: null, source: null, period_end: null, has_customer: false },
    usage: { month: "2026-11", used: 100, limit: 200, period: "total" }, api: false, watches: 0, billing_enabled: true, ...over,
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

  it("sends Team to Stripe Checkout too, at Team's price", async () => {
    let body: Record<string, string> = {};
    server(account(), (url, init) => {
      if (url !== "/api/billing/checkout") return undefined;
      body = JSON.parse(String(init?.body)) as Record<string, string>;
      return jsonResponse(200, { url: "https://checkout.stripe.com/c/pay/cs_team" });
    });
    const to = assign();
    await renderAt("/pricing?plan=team&billing=monthly");
    // the request form shows until the account loads, then the Stripe screen replaces it
    expect(await screen.findByText(/with Team switched on for/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "Get Team" })).toBeInTheDocument();
    expect(screen.getByLabelText("Your plan")).toHaveTextContent("$149");
    await userEvent.click(screen.getByRole("button", { name: /Continue to payment/ }));
    await waitFor(() => expect(to).toEqual(["https://checkout.stripe.com/c/pay/cs_team"]));
    expect(body).toEqual({ plan: "team", billing: "monthly" });
  });

  it("lets a Team plan make a team, invite people and remove them", async () => {
    const team = {
      name: "Acme", role: "owner", active: true, seats: 10, invites: [] as string[],
      members: [
        { account: "google:jane", name: "Jane Doe", email: "jane@acme.example", owner: true },
        { account: "google:sam", name: "Sam", email: "sam@acme.example", owner: false },
      ],
    };
    let state: Record<string, unknown> = { team: null, invitation: null, can_create: true };
    const calls = server(account({ plan: { plan: "team", status: "active", source: "admin", period_end: null, has_customer: false } }), (url, init) => {
      if (url === "/api/team" && init?.method === "POST") state = { team, invitation: null, can_create: false };
      if (url === "/api/team/invites") {
        team.invites = ["pat@acme.example"];
        state = { team, invitation: null, can_create: false };
      }
      if (url === "/api/team/members/google%3Asam") team.members = team.members.slice(0, 1);
      if (url === "/api/team/usage") {
        return jsonResponse(200, { month: "2026-12", used: 300, limit: 15000, people: [
          { account: "google:sam", name: "Sam", email: "sam@acme.example", reports: 2 },
          { account: "google:jane", name: "Jane Doe", email: "jane@acme.example", reports: 1 },
        ] });
      }
      return url.startsWith("/api/team") ? jsonResponse(200, state) : undefined;
    });
    await renderAt("/account");
    await userEvent.type(await screen.findByLabelText("Team name"), "Acme");
    await userEvent.click(screen.getByRole("button", { name: "Make the team" }));
    const members = await screen.findByRole("list", { name: "Team members" });
    expect(within(members).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "Jane Doeownerjane@acme.example",
      "Samsam@acme.exampleRemove",
    ]);
    expect(screen.getByText("People · 2 of 10")).toBeInTheDocument();
    expect(await screen.findByText("Credits this month · 300 of 15,000")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Download CSV" })).toHaveAttribute("href", "/api/team/usage.csv?month=2026-12");

    await userEvent.type(screen.getByLabelText("Email address to invite"), "pat@acme.example");
    await userEvent.click(screen.getByRole("button", { name: "Invite" }));
    expect(await screen.findByText("Invited, not joined yet")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Remove Sam" }));
    await waitFor(() => expect(calls).toContain("DELETE /api/team/members/google%3Asam"));
  });

  it("switches a watch to weekly and connects Slack", async () => {
    const sent: { url: string; body: unknown }[] = [];
    let slack = { connected: false, hint: null as string | null };
    const watch = { slug: "nvidia", company: "NVIDIA", added_at: "2026-11-01T00:00:00Z", next_at: "2026-12-01T00:00:00Z", last_run_at: null, frequency: "monthly" };
    server(account({ plan: { plan: "pro", status: "active", source: "stripe", period_end: null, has_customer: true }, api: true, watches: 5 }), (url, init) => {
      if (init?.method === "PUT") sent.push({ url, body: JSON.parse(String(init.body)) });
      if (url === "/api/watches") return jsonResponse(200, [watch]);
      if (url === "/api/watches/nvidia" && init?.method === "PUT") return jsonResponse(200, { ...watch, frequency: "weekly" });
      if (url === "/api/alerts/slack" && init?.method === "PUT") {
        slack = { connected: true, hint: "…secret" };
        return jsonResponse(200, slack);
      }
      if (url === "/api/alerts/slack") return jsonResponse(200, slack);
      return undefined;
    });
    await renderAt("/account");
    await userEvent.selectOptions(await screen.findByLabelText("How often to research NVIDIA"), "weekly");
    await waitFor(() => expect(screen.getByLabelText("How often to research NVIDIA")).toHaveValue("weekly"));
    await userEvent.type(await screen.findByLabelText("Slack webhook address"), "https://hooks.slack.com/services/T/B/secret");
    await userEvent.click(screen.getByRole("button", { name: "Connect" }));
    expect(await screen.findByText("Connected (…secret)")).toBeInTheDocument();
    expect(sent).toEqual([
      { url: "/api/watches/nvidia", body: { frequency: "weekly" } },
      { url: "/api/alerts/slack", body: { url: "https://hooks.slack.com/services/T/B/secret" } },
    ]);
  });

  it("lets an Enterprise owner make a member an admin", async () => {
    const state = {
      team: { name: "Acme", role: "owner", active: true, seats: 100, invites: [], can_manage: true, admins_allowed: true, members: [
        { account: "google:jane", name: "Jane Doe", email: "jane@acme.example", owner: true, admin: false },
        { account: "google:sam", name: "Sam", email: "sam@acme.example", owner: false, admin: false },
      ] },
      invitation: null, can_create: false,
    };
    const calls = server(account({ plan: { plan: "enterprise", status: "active", source: "admin", period_end: null, has_customer: false } }), (url) =>
      url.startsWith("/api/team") && url !== "/api/team/usage" ? jsonResponse(200, state) : undefined,
    );
    await renderAt("/account");
    await userEvent.click(await screen.findByRole("button", { name: "Make Sam an admin" }));
    await waitFor(() => expect(calls).toContain("PUT /api/team/members/google%3Asam/role"));
  });

  it("shows a member whose team they're on, and an invitation to accept", async () => {
    let state: Record<string, unknown> = { team: null, invitation: { team: "Acme", owner_name: "Olive" }, can_create: false };
    const calls = server(account(), (url) => {
      if (url === "/api/team/accept") {
        state = {
          team: { name: "Acme", role: "member", active: true, seats: 10, invites: [], members: [
            { account: "google:olive", name: "Olive", email: "olive@acme.example", owner: true },
            { account: "google:jane", name: "Jane Doe", email: "jane@acme.example", owner: false },
          ] },
          invitation: null, can_create: false,
        };
      }
      return url.startsWith("/api/team") ? jsonResponse(200, state) : undefined;
    });
    await renderAt("/account");
    expect(await screen.findByText(/invited you to join/)).toHaveTextContent("Olive invited you to join Acme");
    await userEvent.click(screen.getByRole("button", { name: "Join Acme" }));
    expect(await screen.findByText(/You're on/)).toHaveTextContent("You're on Acme");
    expect(screen.queryByRole("button", { name: /Remove/ })).not.toBeInTheDocument(); // only the owner removes
    expect(screen.getByRole("button", { name: "Leave Acme" })).toBeInTheDocument();
    expect(calls).toContain("POST /api/team/accept");
  });

  it("shows Free beside your name in the header on the free plan", async () => {
    server(account());
    await renderAt("/account");
    const badge = await screen.findByTestId("plan-badge");
    expect(badge).toHaveTextContent("Free");
    expect(screen.getByRole("link", { name: /jane@acme\.example.*Free/ })).toHaveAttribute("href", "/account");
  });

  it.each(["executive", "team"] as const)("confirms the selected %s plan", async (plan) => {
    server(account({ plan: { plan, status: "active", source: "stripe", period_end: null, has_customer: true } }));
    await renderAt("/account?checkout=success&plan=" + plan);
    expect(await screen.findByText(new RegExp(plan + " is on", "i"))).toBeInTheDocument();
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

  it("offers a paid plan its way up on the Account page, not in the header: Team owners Enterprise, Pro the plans", async () => {
    const plan = (name: string, source = "stripe") => ({ plan: { plan: name, status: "active", source, period_end: null, has_customer: true } });
    const upgrades = async () => {
      const header = await screen.findByRole("banner");
      await within(header).findByRole("link", { name: /Signed in as/ });
      return within(header).queryAllByRole("link", { name: /^Upgrade/ });
    };
    const planCard = async () => screen.findByRole("region", { name: /^(Team|Pro|Enterprise)$/ });

    server(account(plan("team")));
    await renderAt("/account");
    const toEnterprise = await within(await planCard()).findByRole("link", { name: /Upgrade to Enterprise/ });
    expect(toEnterprise).toHaveAttribute("href", "/pricing?plan=enterprise");
    expect(await upgrades()).toHaveLength(0);
    expect(screen.getByTestId("plan-badge")).toHaveTextContent("Team");
    cleanup();

    server(account(plan("pro")));
    await renderAt("/account");
    expect(await within(await planCard()).findByRole("link", { name: /Compare plans/ })).toHaveAttribute("href", "/pricing");
    expect(await upgrades()).toHaveLength(0);
    cleanup();

    for (const [info, role] of [
      [account(plan("enterprise", "admin")), "visitor"],
      [account(plan("team", "team")), "visitor"], // a member of someone's team: the owner chooses the plan
      [account(plan("pro")), "admin"], // the admin: no upgrade, whatever their own plan
    ] as const) {
      server(info, (url) =>
        url === "/api/access"
          ? jsonResponse(200, { required: true, granted: true, role, google: true, email: true, identity: { kind: "google", name: "Jane Doe", email: "jane@acme.example" } })
          : undefined,
      );
      await renderAt("/account");
      await waitFor(() => expect(screen.getAllByText("jane@acme.example").length).toBeGreaterThan(0));
      await screen.findByTestId("plan-badge"); // the account has loaded
      expect(await upgrades()).toHaveLength(0);
      expect(screen.queryByRole("link", { name: /Upgrade to Enterprise|Compare plans/ })).not.toBeInTheDocument();
      expect(screen.getByTestId("plan-badge")).toBeInTheDocument(); // the plan always shows; only Upgrade goes
      cleanup();
    }
  });

  it("shows your plan and its free credits, what things cost, with an upgrade", async () => {
    server(account());
    await renderAt("/account");
    expect(await screen.findByRole("heading", { level: 2, name: "Starter" })).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Free credits used" })).toHaveAttribute("aria-valuenow", "100");
    expect(screen.getByText("100 of 200 · about 1 report left")).toBeInTheDocument();
    expect(screen.getByText(/A report costs 100 credits.*article the first time\s+costs 10.*Starter includes 200 in total/s)).toBeInTheDocument();
    expect(screen.queryByText(/Resets on/)).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Upgrade to Pro/ })).toHaveAttribute("href", "/pricing?plan=pro");
    expect(screen.getByText(/Monthly watches are part of Pro/)).toBeInTheDocument();
  });

  it("lets Pro manage billing and watched companies", async () => {
    const pro = account({
      plan: { plan: "pro", status: "active", source: "stripe", period_end: 1798000000, has_customer: true },
      usage: { month: "2026-11", used: 400, limit: 3000 }, api: true, watches: 5,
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
    expect(await screen.findByRole("link", { name: /Re-run monthly/ })).toHaveAttribute("href", "/pricing?plan=pro");
    unmount();

    const calls = server(account({ watches: 5 }), (url, init) =>
      url === `/api/watches/${sampleReport.slug}` && init?.method === "PUT"
        ? jsonResponse(200, { slug: sampleReport.slug, company: sampleReport.company, added_at: "", next_at: "", last_run_at: null })
        : undefined,
    );
    await renderAt(`/r/${sampleReport.slug}`);
    const watch = await screen.findByRole("button", { name: /Re-run monthly/ });
    await waitFor(() => expect(watch).toBeEnabled());
    await userEvent.click(watch);
    const watching = await screen.findByRole("button", { name: /Re-running monthly/ });
    expect(watching).toHaveAttribute("aria-pressed", "true");
    expect(watching).toHaveClass("bg-accent-soft", "border-accent");
    expect(calls).toContain(`PUT /api/watches/${sampleReport.slug}`);
  });

  it("says a weekly watch is weekly on the report", async () => {
    server(account({ watches: 5 }), (url, init) =>
      url === "/api/watches" && (init?.method ?? "GET") === "GET"
        ? jsonResponse(200, [{ slug: sampleReport.slug, company: sampleReport.company, frequency: "weekly", added_at: "", next_at: "", last_run_at: null }])
        : undefined,
    );
    await renderAt(`/r/${sampleReport.slug}`);
    expect(await screen.findByRole("button", { name: /Re-running weekly/ })).toHaveAttribute("aria-pressed", "true");
  });

  it("points to Pro when this month's reports are used up", async () => {
    server(account(), (url, init) =>
      url === "/api/reports" && init?.method === "POST"
        ? jsonResponse(402, { detail: "You've used your 2 free reports.", plan: "starter" })
        : undefined,
    );
    await renderAt("/");
    await userEvent.type(await screen.findByLabelText("Company name or website"), "adyen.com{Enter}");
    const alert = await screen.findByText(/used your 2 free reports/);
    expect(within(alert).getByRole("link", { name: "See Pro" })).toHaveAttribute("href", "/pricing?plan=pro");
  });

  it("has terms and a privacy policy anyone can read", async () => {
    handler = () => jsonResponse(200, { required: true, granted: false, role: null, identity: null });
    await renderAt("/privacy");
    expect(await screen.findByRole("heading", { level: 1, name: "Privacy Policy" })).toBeInTheDocument();
    expect(screen.getByText(/Argon2id hash/)).toBeInTheDocument();
    const terms = await renderAt("/terms");
    expect(await screen.findByRole("heading", { level: 1, name: "Terms of Service" })).toBeInTheDocument();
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
      return jsonResponse(401, { detail: "Sign in to continue." });
    };
    return sent;
  };

  it("is public, compares the plans and switches to annual prices", async () => {
    locked();
    await renderAt("/pricing");
    expect(await screen.findByRole("heading", { level: 1, name: /Know Where You Stand/ })).toBeInTheDocument();
    expect(screen.queryByLabelText("Access code")).not.toBeInTheDocument();

    for (const name of ["Starter", "Pro", "Team", "Enterprise"]) {
      expect(screen.getByRole("heading", { level: 2, name })).toBeInTheDocument();
    }
    expect(screen.getByText("Most popular")).toBeInTheDocument();
    expect(screen.getByText("$39")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("radio", { name: /Annual/ }));
    expect(screen.getByText("$32")).toBeInTheDocument();
    expect(screen.getByText("$384 billed annually")).toBeInTheDocument();

    const table = screen.getByRole("table", { name: "What each plan includes" });
    expect(within(table).getByRole("rowheader", { name: "Credits" })).toBeInTheDocument();
    expect(within(table).getByRole("rowheader", { name: "Reading an AI-written article, the first time" })).toBeInTheDocument();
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

    expect(await screen.findByRole("heading", { name: "Thanks, We'll Be in Touch" })).toBeInTheDocument();
    expect(screen.getByText("jane@acme.example")).toBeInTheDocument();
    expect(sent).toEqual([{ plan: "pro", billing: "annual", email: "jane@acme.example", company: "Acme" }]);
  });

  it("is linked from the landing page", async () => {
    locked();
    await renderAt("/");
    await screen.findAllByRole("link", { name: /^Get Started/ });
    expect(screen.getAllByRole("link", { name: /pricing/i })[0]).toHaveAttribute("href", "/pricing");
  });
});

describe("API docs and keys", () => {
  it("documents the API publicly, with examples in three languages", async () => {
    handler = (url) => (url === "/api/access" ? jsonResponse(200, { required: true, granted: false }) : jsonResponse(401, {}));
    await renderAt("/docs/api");
    expect(await screen.findByRole("heading", { level: 1, name: "Compete API" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Access code")).not.toBeInTheDocument();
    for (const title of ["List Your Reports", "Get a Report", "Start a Report", "Check a Run", "Errors", "Limits"]) {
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

  it("explains that keys need an account in an open app", async () => {
    handler = (url) =>
      url === "/api/access"
        ? jsonResponse(200, { required: false, granted: true, role: null, identity: null })
        : url === "/api/reports"
          ? jsonResponse(200, sampleList)
          : jsonResponse(403, {});
    await renderAt("/keys");
    expect(await screen.findByText(/API keys need an account/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Make key" })).not.toBeInTheDocument();
  });
});

describe("Signals", () => {
  const account = (tracked: number) => ({
    account: "google:jane", kind: "google",
    plan: { plan: tracked ? "pro" : "starter", status: tracked ? "active" : null, source: null, period_end: null, has_customer: false },
    usage: { month: "2026-12", used: 100, limit: 3000, period: "month" }, api: true, watches: 5, tracked, billing_enabled: true,
  });
  const northwind = {
    key: "northwind-robotics", name: "Northwind Robotics", website: "northwind.example",
    probes: [{ source: "jobs", arg: "greenhouse:northwind", label: "Greenhouse job board: northwind" }],
    checks: [{ source: "jobs", next_at: "2026-12-05T10:00:00Z", last_at: "2026-12-04T10:00:00Z", last_error: null }],
    since: "2026-12-01T10:00:00Z",
  };
  const signal = (id: number, title: string, score: number, day: string) => ({
    id, company_key: "northwind-robotics", company: "Northwind Robotics", source: "filings", kind: "8-K", subject: String(id),
    title, detail: "Items 5.02.", evidence_url: `https://www.sec.gov/${id}`, score, category: "leadership", occurred_at: day,
    detected_at: `${day}T12:00:00Z`,
  });
  const server = (tracked: number, list: unknown[] = [northwind]) => {
    const calls: string[] = [];
    handler = (url, init) => {
      calls.push(`${init?.method ?? "GET"} ${url}${init?.body ? ` ${String(init.body)}` : ""}`);
      if (url === "/api/access")
        return jsonResponse(200, { required: true, granted: true, role: "visitor", google: true, email: true, identity: { kind: "google", name: "Jane Doe", email: "jane@acme.example" } });
      if (url === "/api/account") return jsonResponse(200, account(tracked));
      if (url === "/api/tracked" && init?.method === "PUT") {
        const body = JSON.parse(String(init.body)) as { company: string };
        const profile = sampleReport.companies.find((c) => c.name === body.company);
        const website = profile?.is_target ? sampleReport.website : profile?.website;
        return jsonResponse(200, { ...northwind, key: "server-key-" + body.company, name: body.company, website });
      }
      if (url === "/api/tracked") return jsonResponse(200, list);
      if (url.startsWith("/api/tracked/") && init?.method === "DELETE") return new Response(null, { status: 204 });
      if (url.endsWith("/feedback") && init?.method === "PUT") return new Response(null, { status: 204 });
      if (url === `/api/reports/${sampleReport.slug}/changes`)
        return jsonResponse(200, {
          since: "2026-11-20T09:00:00Z",
          signals: [{ ...signal(11, "Filed an 8-K: a material agreement", 4, "2026-11-28"), why: "A new supply deal." }],
        });
      if (url === `/api/reports/${sampleReport.slug}/signals`)
        return jsonResponse(200, tracked ? [{ ...signal(9, "Open roles up 38%: 184 → 254", 3, "2026-12-03"), source: "jobs" }] : []);
      if (url === "/api/signals/settings")
        return jsonResponse(200, init?.method === "PUT"
          ? { ...JSON.parse(String(init.body)), slack_connected: false, email: true }
          : { digest: "weekly", slack_min_score: 4, slack_connected: false, email: true });
      if (url.startsWith("/api/signals"))
        return jsonResponse(200, {
          signals: [{ ...signal(2, "Filed an 8-K: directors or officers changed", 4, "2026-12-02"), rule_score: 3,
            why: "A finance leadership change mid-quarter often comes before new guidance.",
            also: [{ url: "https://b.example/1", outlet: "b.example" }] }],
          tracked: list.length,
        });
      if (url === "/api/watches") return jsonResponse(200, []);
      if (url === `/api/reports/${sampleReport.slug}`) return jsonResponse(200, sampleReport);
      if (url === `/api/reports/${sampleReport.slug}/rivals`) return jsonResponse(200, rivalReports);
      if (url === "/api/reports" && init?.method === "POST") return jsonResponse(202, { status: "queued", job_id: "rival-job" });
      return jsonResponse(200, sampleList);
    };
    return calls;
  };
  let rivalReports: RivalReports = { free: false, upgrade: false, rivals: [] };

  it("lists what changed at your tracked companies, with the evidence", async () => {
    const calls = server(10);
    await renderAt("/signals");
    expect(await screen.findByRole("heading", { level: 1, name: "Signals" })).toBeInTheDocument();
    expect(await screen.findByText("Tracking 1 of 10")).toBeInTheDocument();
    const card = (await screen.findByText("Filed an 8-K: directors or officers changed")).closest("li")!;
    expect(within(card).getByText("High")).toBeInTheDocument(); // significance in words, not just colour
    expect(within(card).getByText("SEC filing")).toBeInTheDocument();
    expect(within(card).getByRole("link", { name: /Evidence/ })).toHaveAttribute("href", "https://www.sec.gov/2");
    expect(within(card).getByText(/A finance leadership change mid-quarter/)).toBeInTheDocument(); // why it matters
    expect(within(card).getByText("Also in 1 more outlet: b.example")).toBeInTheDocument();
    expect(within(card).getByText("High")).toHaveAttribute("title", "Refined from Medium with the company's context");

    // Alerts: the digest and the Slack threshold
    const alerts = screen.getByRole("region", { name: "Alerts" });
    await userEvent.selectOptions(within(alerts).getByLabelText("Email digest"), "daily");
    await waitFor(() => expect(calls).toContain('PUT /api/signals/settings {"digest":"daily","slack_min_score":4}'));
    expect(await within(alerts).findByRole("status")).toHaveTextContent("Saved");
    expect(within(alerts).getByRole("link", { name: "add one on your account page" })).toHaveAttribute("href", "/account");
    expect(calls).toContain("GET /api/signals?min_score=2");

    await userEvent.click(screen.getByLabelText("Show minor changes"));
    await waitFor(() => expect(calls).toContain("GET /api/signals?min_score=1"));
    await userEvent.selectOptions(screen.getByLabelText("Company"), "northwind-robotics");
    await waitFor(() => expect(calls).toContain("GET /api/signals?company=northwind-robotics&min_score=1"));

    // 👍/👎: grey until chosen, and choosing again takes it back (on the new filter's own list)
    const shown = (await screen.findByText("Filed an 8-K: directors or officers changed")).closest("li")!;
    const yes = within(shown).getByRole("button", { name: /Yes/ });
    expect(yes).toHaveAttribute("aria-pressed", "false");
    await userEvent.click(yes);
    await waitFor(() => expect(calls).toContain('PUT /api/signals/2/feedback {"useful":true}'));
    expect(yes).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(yes);
    await waitFor(() => expect(calls).toContain('PUT /api/signals/2/feedback {"useful":null}'));

    await userEvent.click(screen.getByRole("button", { name: "Stop tracking Northwind Robotics" }));
    await waitFor(() => expect(calls).toContain("DELETE /api/tracked/northwind-robotics"));
  });

  it("never lets a slower answer to an earlier filter replace the current one", async () => {
    server(10);
    const base = handler;
    let slow: (r: Response) => void = () => {};
    handler = (url, init) => {
      if (url === "/api/signals?min_score=1")
        return new Promise<Response>((resolve) => (slow = resolve)) as unknown as Response;
      if (url === "/api/signals?company=northwind-robotics&min_score=1")
        return jsonResponse(200, { signals: [signal(5, "The current filter's signal", 3, "2026-12-01")], tracked: 1 });
      return base(url, init);
    };
    await renderAt("/signals");
    await screen.findByText("Filed an 8-K: directors or officers changed");
    await userEvent.click(screen.getByLabelText("Show minor changes")); // slow
    await userEvent.selectOptions(screen.getByLabelText("Company"), "northwind-robotics"); // fast
    expect(await screen.findByText("The current filter's signal")).toBeInTheDocument();
    await act(async () => {
      slow(jsonResponse(200, { signals: [signal(6, "A stale answer", 3, "2026-12-01")], tracked: 1 }));
      await Promise.resolve();
    });
    expect(screen.queryByText("A stale answer")).not.toBeInTheDocument();
    expect(screen.getByText("The current filter's signal")).toBeInTheDocument();
  });

  it("explains an empty feed, and sends a Starter account to the plans", async () => {
    server(10, []);
    await renderAt("/signals");
    expect(await screen.findByText(/Nothing tracked yet/)).toBeInTheDocument();
    cleanup();
    server(0);
    const router = await renderAt("/signals");
    await waitFor(() => expect(router.state.location.pathname).toBe("/pricing")); // a paid feature
    expect(router.state.location.search).toBe("?plan=pro");
  });

  it("tracks a report's companies from their cards", async () => {
    const calls = server(10, []);
    await renderAt(`/r/${sampleReport.slug}`);
    const rival = sampleReport.companies.find((c) => !c.is_target)!;
    // on its card, and under the scorecard (Your Competitors), in step
    const [button] = await screen.findAllByRole("button", { name: `Track ${rival.name}` });
    await waitFor(() => expect(button).toBeEnabled()); // once the list has loaded
    await userEvent.click(button!);
    await waitFor(() =>
      expect(calls).toContain(`PUT /api/tracked ${JSON.stringify({ report: sampleReport.slug, company: rival.name })}`),
    );
    const tracking = await screen.findAllByRole("button", { name: `Tracking ${rival.name}: stop` });
    expect(tracking).toHaveLength(2);
    for (const b of tracking) expect(b).toHaveAttribute("aria-pressed", "true");

    // The subject has a Track button in the header too, in step with its card's.
    const target = sampleReport.companies.find((c) => c.is_target)!;
    const header = screen.getAllByRole("button", { name: `Track ${target.name}` }).find((b) => b.textContent === "Daily alerts")!;
    expect(header).toBeInTheDocument();
    await userEvent.click(header);
    await waitFor(() =>
      expect(calls).toContain(`PUT /api/tracked ${JSON.stringify({ report: sampleReport.slug, company: target.name })}`),
    );
    const both = await screen.findAllByRole("button", { name: `Tracking ${target.name}: stop` });
    expect(both).toHaveLength(2);
    expect(both.map((b) => b.textContent)).toEqual(["Getting daily alerts", "Tracking"]);
  });

  it("shows Upgrade, not Pricing, in the header to a signed-in Starter account", async () => {
    server(0); // Starter
    await renderAt("/signals");
    const header = await screen.findByRole("banner");
    expect(await within(header).findByRole("link", { name: "Upgrade" })).toHaveAttribute("href", "/pricing");
    expect(within(header).queryByRole("link", { name: "Pricing" })).not.toBeInTheDocument();
  });

  it("shows what changed since a report's previous version", async () => {
    server(10, []);
    await renderAt(`/r/${sampleReport.slug}`);
    const section = await screen.findByRole("region", { name: /What Changed Since the Last Version/ });
    expect(within(section).getByText("Filed an 8-K: a material agreement")).toBeInTheDocument();
    expect(within(section).getByText(/Since Nov 20, 2026/)).toBeInTheDocument();
    expect(within(section).queryByRole("button", { name: /Yes/ })).not.toBeInTheDocument(); // history isn't rated here
  });

  it("shows a report's recent signals for the companies you track", async () => {
    server(10, []);
    await renderAt(`/r/${sampleReport.slug}`);
    const section = await screen.findByRole("region", { name: /^Recent Signals/ });
    expect(within(section).getByText("Open roles up 38%: 184 → 254")).toBeInTheDocument();
    expect(within(section).getByRole("link", { name: /All signals/ })).toHaveAttribute("href", "/signals");
    expect(screen.getAllByRole("link", { name: "Recent Signals" })[0]).toHaveAttribute("href", "#signals"); // in the sidebar
  });

  it("lets whoever created a report open its rivals' full reports, free on a paid plan", async () => {
    const [first, second] = sampleReport.companies.filter((c) => !c.is_target);
    rivalReports = {
      free: true,
      upgrade: false,
      rivals: [
        { name: first!.name, website: "first.example", slug: "first-rival" }, // yours already
        { name: second!.name, website: "second.example", slug: null },
      ],
    };
    const calls = server(10, []);
    const router = await renderAt(`/r/${sampleReport.slug}`);
    // on each rival's card, and under the scorecard (Your Competitors)
    const links = await screen.findAllByRole("link", { name: "Full report" });
    expect(links).toHaveLength(2);
    for (const link of links) expect(link).toHaveAttribute("href", "/r/first-rival");
    await userEvent.click(screen.getAllByRole("button", { name: /Full report/ })[0]!);
    await waitFor(() =>
      expect(calls).toContain(`POST /api/reports ${JSON.stringify({ website: "second.example", rival_of: sampleReport.slug, refresh: false })}`),
    );
    await waitFor(() => expect(router.state.location.pathname).toBe("/jobs/rival-job"));

    cleanup();
    rivalReports = { free: false, upgrade: true, rivals: [{ name: second!.name, website: "second.example", slug: null }] };
    server(0);
    await renderAt(`/r/${sampleReport.slug}`);
    const offers = await screen.findAllByRole("link", { name: `${second!.name}'s full report: free with Pro for reports you create. Get Pro` });
    for (const offer of offers) expect(offer).toHaveAttribute("href", "/pricing?plan=pro");
    rivalReports = { free: false, upgrade: false, rivals: [] };
  });

  it("lists each competitor under the scorecard with its Track and Battlecard", async () => {
    server(10, []);
    await renderAt(`/r/${sampleReport.slug}`);
    const section = await screen.findByRole("region", { name: "Your Competitors" });
    const rivals = sampleReport.companies.filter((c) => !c.is_target);
    for (const rival of rivals) {
      expect(within(section).getByText(rival.name)).toBeInTheDocument();
      expect(await within(section).findByRole("button", { name: `Track ${rival.name}` })).toBeInTheDocument();
    }
    const cards = within(section).getAllByRole("link", { name: "Battlecard" });
    expect(cards).toHaveLength(rivals.length);
    expect(cards[0]!.getAttribute("href")).toMatch(new RegExp(`^/r/${sampleReport.slug}/battlecard/.+`));
  });

  it("offers tracking to a Starter account as a Pro feature, without a Signals link in the header", async () => {
    server(0);
    await renderAt(`/r/${sampleReport.slug}`);
    const target = sampleReport.companies.find((c) => c.is_target)!;
    const offers = await screen.findAllByRole("link", { name: `Track ${target.name} for signals: a Pro feature. Get Pro` });
    expect(offers).toHaveLength(2); // in the header, and on its card
    for (const offer of offers) expect(offer).toHaveAttribute("href", "/pricing?plan=pro");
    expect(within(screen.getByRole("navigation", { name: "Main" })).queryByRole("link", { name: "Signals" })).toBeNull();
    cleanup();
    server(10, []); // on Pro, the header links Signals
    await renderAt(`/r/${sampleReport.slug}`);
    expect(
      await within(screen.getByRole("navigation", { name: "Main" })).findByRole("link", { name: "Signals" }),
    ).toHaveAttribute("href", "/signals");
  });
});

describe("Front page briefing", () => {
  const signedIn = { required: true, granted: true, role: "visitor", identity: { kind: "email", name: "Jane", email: "jane@acme.example" } };
  const story = (n: number, extra: Partial<Record<string, unknown>> = {}) => ({
    slug: "northwind-robotics", report: "Northwind Robotics", company: n === 1 ? "Contoso Automation" : "Northwind Robotics",
    title: `Headline number ${n}`, short: `Short ${n}`, summary: `Summary of story ${n}.`, outlet: "news.example",
    day: `2026-12-0${n}`, url: `https://news.example/story-${n}`, image: true, large: false, ...extra,
  });
  const briefing = (paid: boolean) => ({
    generated_at: "2026-12-06T09:00:00Z",
    lead: story(5, { large: true, title: "Northwind opens a second plant" }),
    stories: [story(1), story(2, { image: false })],
    highlights: [
      { kind: "growth", slug: "northwind-robotics", company: "Northwind Robotics", title: "Revenue FY2025", detail: null, value: "$1.31B", change: "+17.0%", up: true },
      ...(paid ? [{ kind: "risk", slug: "northwind-robotics", company: "Northwind Robotics", title: "Actuator supply", detail: "One supplier.", value: null, change: null, up: null }] : []),
    ],
    ticker: [
      { kind: "figure", company: "Northwind Robotics", text: "Revenue FY2025", value: "$1.31B", change: "+17.0%", up: true, slug: "northwind-robotics" },
      { kind: "news", company: "Contoso Automation", text: "Contoso cuts prices", value: null, change: null, up: null, slug: "northwind-robotics" },
      ...(paid ? [{ kind: "signal", company: "Northwind Robotics", text: "Open roles up 38%", value: null, change: null, up: null, slug: null }] : []),
    ],
    story_count: 3,
    companies: 2,
    signals: paid ? [{ company: "Northwind Robotics", title: "Filed an 8-K", score: 4, source: "filings", day: "2026-12-05", url: null }] : null,
    signals_teaser: paid ? null : 3,
  });
  const serve = (paid: boolean) => {
    const calls: string[] = [];
    handler = (url, init) => {
      calls.push(`${init?.method ?? "GET"} ${url}`);
      if (url === "/api/access") return jsonResponse(200, signedIn);
      if (url === "/api/briefing") return jsonResponse(200, briefing(paid));
      if (url === "/api/briefing/open/northwind-robotics") return jsonResponse(200, { slug: "northwind-robotics" });
      if (url === `/api/reports/${sampleReport.slug}`) return jsonResponse(200, sampleReport);
      return jsonResponse(200, sampleList);
    };
    return calls;
  };

  it("links its story count to every story, each opening its article in a new tab with View Full Report", async () => {
    const calls = serve(true);
    const all = [story(5, { title: "Northwind opens a second plant" }), story(1), story(2, { image: false }), story(3, { company: "Fabrikam Systems", title: "Fabrikam wins a contract" })];
    const base = handler;
    handler = (url, init) => (url === "/api/briefing/stories" ? jsonResponse(200, { stories: all, story_count: 4, companies: 3 }) : base(url, init));
    await renderAt("/");
    const front = await screen.findByRole("region", { name: "Your Briefing" });
    const count = within(front).getByRole("link", { name: "3 stories from 2 companies" });
    expect(count).toHaveAttribute("href", "/stories");
    await userEvent.click(count);

    expect(await screen.findByRole("heading", { level: 1, name: "All Stories" })).toBeInTheDocument();
    const list = await screen.findByRole("list", { name: "Stories" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(4);
    const headline = within(list).getByRole("link", { name: /Fabrikam wins a contract.*opens the article in a new tab/ });
    expect(headline).toHaveAttribute("href", "https://news.example/story-3");
    expect(headline).toHaveAttribute("target", "_blank");
    const buttons = within(list).getAllByRole("link", { name: /^View Full Report/ });
    expect(buttons).toHaveLength(4);
    expect(buttons[0]).toHaveTextContent("View Full Report");
    await userEvent.click(buttons[0]!); // adds the report first, then opens it
    await waitFor(() => expect(calls).toContain("POST /api/briefing/open/northwind-robotics"));
  });

  it("shows every story 50 at a time", async () => {
    serve(true);
    vi.stubGlobal("scrollTo", () => undefined);
    const all = Array.from({ length: 120 }, (_, i) =>
      story(1, { title: `Story ${i + 1}`, url: `https://news.example/n-${i + 1}`, company: i === 119 ? "Fabrikam Systems" : "Northwind Robotics" }),
    );
    const base = handler;
    handler = (url, init) => (url === "/api/briefing/stories" ? jsonResponse(200, { stories: all, story_count: 120, companies: 2 }) : base(url, init));
    await renderAt("/stories");
    const items = async () => within(await screen.findByRole("list", { name: "Stories" })).getAllByRole("listitem");
    expect(await items()).toHaveLength(50);
    const pager = screen.getByRole("navigation", { name: "Pages of stories" });
    expect(pager).toHaveTextContent("1–50 of 120 · Page 1 of 3");
    expect(within(pager).getByRole("button", { name: "Previous" })).toBeDisabled();
    await userEvent.click(within(pager).getByRole("button", { name: "Next" }));
    expect(screen.getByRole("navigation", { name: "Pages of stories" })).toHaveTextContent("51–100 of 120 · Page 2 of 3");
    expect((await items())[0]).toHaveTextContent("Story 51");
    await userEvent.click(within(screen.getByRole("navigation", { name: "Pages of stories" })).getByRole("button", { name: "Next" }));
    expect(await items()).toHaveLength(20);
    expect(within(screen.getByRole("navigation", { name: "Pages of stories" })).getByRole("button", { name: "Next" })).toBeDisabled();
    // a filter starts again from its first page (one story: no pages)
    await userEvent.type(screen.getByLabelText("Filter stories"), "fabrikam");
    expect(await items()).toHaveLength(1);
    expect(screen.queryByRole("navigation", { name: "Pages of stories" })).not.toBeInTheDocument();
  });

  it("lists the articles written from reports among the stories, opening their page in a new tab", async () => {
    serve(true);
    const written = story(9, {
      title: "Northwind keeps its lead", url: "/r/northwind-robotics/article", outlet: "Compete", day: "2026-12-07", kind: "article",
    });
    const base = handler;
    handler = (url, init) =>
      url === "/api/briefing/stories" ? jsonResponse(200, { stories: [written, story(5), story(1)], story_count: 3, companies: 2 }) : base(url, init);
    await renderAt("/stories");
    const items = within(await screen.findByRole("list", { name: "Stories" })).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("AI-written");
    const link = within(items[0]!).getByRole("link", { name: /Northwind keeps its lead.*opens the article in a new tab/ });
    expect(link).toHaveAttribute("href", "/r/northwind-robotics/article");
    expect(link).toHaveAttribute("target", "_blank");
    expect(items[0]!.querySelector("img")).toHaveAttribute("src", "/api/reports/northwind-robotics/article/image");
    expect(within(items[0]!).getByRole("link", { name: /^View Full Report/ })).toHaveAttribute("href", "/r/northwind-robotics");
    expect(items[1]).not.toHaveTextContent("AI-written");
  });

  it("filters every story by company, headline or outlet", async () => {
    serve(true);
    const all = [story(1), story(3, { company: "Fabrikam Systems", title: "Fabrikam wins a contract" })];
    const base = handler;
    handler = (url, init) => (url === "/api/briefing/stories" ? jsonResponse(200, { stories: all, story_count: 2, companies: 2 }) : base(url, init));
    await renderAt("/stories");
    await screen.findByRole("list", { name: "Stories" });
    await userEvent.type(screen.getByLabelText("Filter stories"), "fabrikam");
    const list = await screen.findByRole("list", { name: "Stories" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(1);
    expect(screen.getByText("1 of 2")).toBeInTheDocument();
  });

  it("leads with the newest story, then the top stories, signals and highlights", async () => {
    serve(true);
    await renderAt("/");
    const front = await screen.findByRole("region", { name: "Your Briefing" });
    expect(
      within(front).getByText((_, el) => el?.tagName === "P" && el.textContent === "3 stories from 2 companies"),
    ).toBeInTheDocument();
    // your signals: part of the briefing, first under its masthead, before the lead story
    const signals = within(front).getByRole("region", { name: /^Your Signals/ });
    expect(within(signals).getByText("1 recent signal")).toBeInTheDocument();
    expect(within(signals).getByText("Filed an 8-K")).toBeInTheDocument();
    expect(within(signals).getByRole("link", { name: "All signals" })).toHaveAttribute("href", "/signals");
    const lead = within(front).getByRole("article", { name: /^Northwind opens a second plant/ });
    expect(within(lead).getByText("Summary of story 5.")).toBeInTheDocument();
    expect(lead.querySelector("img")).toHaveAttribute("src", `/api/news-image?url=${encodeURIComponent("https://news.example/story-5")}&size=large`);
    // the headline opens the article itself, in a new tab; the report is a link of its own
    const headline = within(lead).getByRole("link", { name: /Northwind opens a second plant.*opens the article in a new tab/ });
    expect(headline).toHaveAttribute("href", "https://news.example/story-5");
    expect(headline).toHaveAttribute("target", "_blank");
    expect(headline).toHaveAttribute("rel", "noopener noreferrer");
    expect(within(lead).getByRole("link", { name: "Northwind Robotics competitor report" })).toHaveAttribute("href", "/r/northwind-robotics");
    expect(within(front).getByText("Headline number 1")).toBeInTheDocument();
    expect(signals.compareDocumentPosition(lead) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(front).getAllByText("Filed an 8-K")).toHaveLength(1); // only in Your Signals
    expect(within(front).getByText("Actuator supply")).toBeInTheDocument(); // from the reports
    expect(screen.queryByRole("heading", { name: "How It Works" })).toBeNull(); // the steps banner made way
  });

  it("opens each story's article in a new tab, and its report from its own link", async () => {
    const calls = serve(true);
    const router = await renderAt("/");
    const front = await screen.findByRole("region", { name: "Your Briefing" });
    const story = within(front).getByRole("link", { name: /Headline number 1/ });
    expect(story).toHaveAttribute("href", "https://news.example/story-1"); // the article, not a report
    expect(story).toHaveAttribute("target", "_blank");
    const second = within(front).getByRole("link", { name: /Headline number 2/ });
    expect(second).toHaveAttribute("href", "https://news.example/story-2"); // each its own
    const reportLink = within(front).getAllByRole("link", { name: "In the Northwind Robotics competitor report" })[0]!;
    await userEvent.click(reportLink);
    await waitFor(() => expect(calls).toContain("POST /api/briefing/open/northwind-robotics"));
    await waitFor(() => expect(router.state.location.pathname).toBe("/r/northwind-robotics"));
  });

  it("shows a Starter account a locked signals teaser", async () => {
    serve(false);
    await renderAt("/");
    const front = await screen.findByRole("region", { name: "Your Briefing" });
    const signals = within(front).getByRole("region", { name: /^Your Signals/ });
    expect(within(signals).getByText("3 changes at tracked companies this week")).toBeInTheDocument();
    expect(within(signals).getByRole("link", { name: "See the plans" })).toHaveAttribute("href", "/pricing?plan=pro");
    expect(screen.queryByText("Filed an 8-K")).toBeNull();
    expect(screen.queryByText("Actuator supply")).toBeNull(); // a paid plan's risk highlight
    expect(screen.queryByRole("link", { name: "All signals" })).toBeNull();
  });

  it("hides the ticker for now (SHOW_TICKER in Layout.tsx)", async () => {
    serve(true);
    await renderAt("/");
    await screen.findByRole("region", { name: "Your Briefing" });
    expect(screen.queryByRole("region", { name: "Briefing ticker" })).toBeNull();
  });

  // Off while SHOW_TICKER is false in Layout.tsx: turn it back on with it.
  it.skip("rolls the ticker under the header, pausable, read once by screen readers", async () => {
    serve(true);
    await renderAt("/");
    const ticker = await screen.findByRole("region", { name: "Briefing ticker" });
    const lists = ticker.querySelectorAll("ul");
    expect(lists).toHaveLength(2); // the second copy makes the loop seamless…
    expect(lists[1]).toHaveAttribute("aria-hidden", "true"); // …and is hidden from screen readers
    for (const link of lists[1]!.querySelectorAll("a")) expect(link).toHaveAttribute("tabindex", "-1");
    const visible = within(lists[0] as HTMLElement);
    const revenue = visible.getByText("Revenue FY2025").closest("a")!;
    expect(revenue).toHaveAttribute("href", "/r/northwind-robotics");
    expect(revenue).toHaveTextContent("Northwind Robotics Revenue FY2025 $1.31B ▲up 17.0%"); // "up" for screen readers
    expect(visible.getByText("Open roles up 38%").closest("a")).toHaveAttribute("href", "/signals");
    const pause = within(ticker).getByRole("button", { name: "Pause the ticker" });
    await userEvent.click(pause);
    expect(within(ticker).getByRole("button", { name: "Play the ticker" })).toHaveAttribute("aria-pressed", "true");
    expect(ticker.querySelector(".ticker-track")).toHaveClass("ticker-paused");
  });

  it("falls back to the plain search when the briefing can't be read", async () => {
    handler = (url) =>
      url === "/api/access" ? jsonResponse(200, signedIn) : url === "/api/briefing" ? jsonResponse(200, { unexpected: true }) : jsonResponse(200, sampleList);
    await renderAt("/");
    // the compact search while it loads, then the centred one the page had before the briefing
    expect(await screen.findByText("Multi-agent research · cited sources")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: /Know Where a Company Stands/ })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Briefing ticker" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Your Briefing" })).toBeNull();
  });
});

describe("Credits left", () => {
  const account = (plan: string, used: number, limit: number | null, period: "month" | "total") => ({
    account: "email:e1", kind: "email", plan: { plan, status: "active", source: "stripe", period_end: null, has_customer: false },
    usage: { month: "2026-12", used, limit, period }, api: plan !== "starter", watches: 0, tracked: 0, billing_enabled: false,
  });
  const serve = (info: unknown) => {
    handler = (url) =>
      url === "/api/access"
        ? jsonResponse(200, { required: true, granted: true, role: "visitor", identity: { kind: "email", name: "Jane", email: "jane@acme.example" } })
        : url === "/api/account"
          ? jsonResponse(200, info)
          : url === `/api/reports/${sampleReport.slug}`
            ? jsonResponse(200, sampleReport)
            : jsonResponse(200, sampleList);
  };

  it("shows how many credits are left this month, on every page", async () => {
    serve(account("pro", 710, 3000, "month"));
    await renderAt("/");
    const name = "2,290 of 3,000 credits left this month: about 22 reports (a report is 100, an article 10)";
    const chip = await screen.findByRole("link", { name });
    expect(chip).toHaveAttribute("href", "/account");
    expect(chip).toHaveTextContent("2,290");
    cleanup();
    serve(account("pro", 710, 3000, "month"));
    await renderAt(`/r/${sampleReport.slug}`); // another page: the header carries it everywhere
    expect(await screen.findByRole("link", { name })).toBeInTheDocument();
  });

  it("counts Starter's free credits, warns when not even an article's are left, and says Unlimited where there's no limit", async () => {
    serve(account("starter", 195, 200, "total"));
    await renderAt("/");
    const none = await screen.findByRole("link", { name: "5 of 200 free credits left: about 0 reports (a report is 100, an article 10): upgrade for more" });
    expect(none).toHaveAttribute("href", "/pricing");
    cleanup();
    serve(account("enterprise", 4000, null, "month"));
    await renderAt("/");
    expect(await screen.findByRole("link", { name: /Unlimited/ })).toHaveAttribute("title", "Your plan has no credit limit");
  });
});

describe("Articles written from a report", () => {
  const signedIn = { required: true, granted: true, role: "visitor", identity: { kind: "email", name: "Jane", email: "jane@acme.example" } };
  const article = {
    slug: sampleReport.slug, company: sampleReport.company, sector: sampleReport.sector, version: 1,
    report_date: sampleReport.generated_at, written_at: "2026-12-07T05:00:00Z",
    headline: "Northwind holds its lead as rivals cut prices", dek: "Why it matters, in one line.",
    paragraphs: ["First paragraph of the story.", "Second paragraph of the story."],
    image: true, image_alt: "Robots in a warehouse aisle", model: "mock", dropped: 0,
  };
  const serve = (states: Record<string, unknown>[]) => {
    const calls: string[] = [];
    handler = (url, init) => {
      calls.push(`${init?.method ?? "GET"} ${url}`);
      if (url === "/api/access") return jsonResponse(200, signedIn);
      if (url === `/api/reports/${sampleReport.slug}/article`) {
        const state = states.length > 1 ? states.shift()! : states[0]!;
        return jsonResponse(state.status === "writing" ? 202 : 200, state);
      }
      if (url === `/api/reports/${sampleReport.slug}`) return jsonResponse(200, sampleReport);
      return jsonResponse(200, sampleList);
    };
    return calls;
  };

  it("offers Read article on a report", async () => {
    serve([{ status: "none", article: null, message: null }]);
    await renderAt(`/r/${sampleReport.slug}`);
    expect(await screen.findByRole("link", { name: "Read article" })).toHaveAttribute("href", `/r/${sampleReport.slug}/article`);
  });

  it("starts the article, shows it being written, then the article with its labelled picture", async () => {
    const writing = { status: "writing", article: null, message: null };
    const calls = serve([
      { status: "none", article: null, message: null },
      writing,
      writing,
      { status: "locked", article: null, message: "Read this article for 10 credits" },
      { status: "ready", article, message: null },
    ]);
    await renderAt(`/r/${sampleReport.slug}/article`);
    expect(await screen.findByRole("heading", { name: "Writing the article" })).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Writing the article" })).toBeInTheDocument();
    expect(calls).toContain(`POST /api/reports/${sampleReport.slug}/article`);
    const unlock = await screen.findByRole("button", { name: "Read this article for 10 credits" }, { timeout: 8000 });
    expect(calls.filter((call) => call.startsWith("POST"))).toHaveLength(1);
    await userEvent.click(unlock);
    const headline = await screen.findByRole("heading", { level: 1, name: article.headline });
    expect(calls.filter((call) => call.startsWith("POST"))).toHaveLength(2);
    expect(headline).toBeInTheDocument();
    expect(screen.getByText("Second paragraph of the story.")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Robots in a warehouse aisle" })).toHaveAttribute(
      "src",
      `/api/reports/${sampleReport.slug}/article/image`,
    );
    expect(screen.getByText(/AI-generated image for illustration/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Read the full report/ })).toHaveAttribute("href", `/r/${sampleReport.slug}`);
  }, 12000);

  it("opens a written article at once, and offers Try again after a failure", async () => {
    let calls = serve([{ status: "ready", article, message: null }]);
    await renderAt(`/r/${sampleReport.slug}/article`);
    expect(await screen.findByRole("heading", { level: 1, name: article.headline })).toBeInTheDocument();
    expect(calls.filter((c) => c.startsWith("POST"))).toEqual([]); // written already: nothing started
    cleanup();

    calls = serve([{ status: "failed", article: null, message: "Couldn't write the article this time." }, { status: "failed", article: null, message: "Couldn't write the article this time." }]);
    await renderAt(`/r/${sampleReport.slug}/article`);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Couldn't write the article this time.");
    await userEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(calls.filter((c) => c.startsWith("POST")).length).toBeGreaterThanOrEqual(2));
  });

  it("stops waiting when the article is no longer being written, and offers Try again", async () => {
    const none = { status: "none", article: null, message: null };
    serve([none, { status: "writing", article: null, message: null }, none, none]);
    await renderAt(`/r/${sampleReport.slug}/article`);
    expect(await screen.findByRole("heading", { name: "Writing the article" })).toBeInTheDocument();
    const alert = await screen.findByRole("alert", {}, { timeout: 9000 }); // two polls of "none"
    expect(alert).toHaveTextContent("The article stopped being written.");
    expect(within(alert).getByRole("button", { name: "Try again" })).toBeInTheDocument();
  }, 12000);

  it("leads the front page with the newest article", async () => {
    handler = (url) => {
      if (url === "/api/access") return jsonResponse(200, signedIn);
      if (url === "/api/briefing")
        return jsonResponse(200, {
          generated_at: "2026-12-07T05:00:00Z",
          article: { slug: article.slug, company: article.company, sector: article.sector, headline: article.headline, dek: article.dek, image: true, image_alt: article.image_alt, written_at: article.written_at },
          lead: null, stories: [], highlights: [], ticker: [], story_count: 0, companies: 0, signals: null, signals_teaser: 2,
        });
      return jsonResponse(200, sampleList);
    };
    await renderAt("/");
    const lead = await screen.findByRole("article", { name: article.headline });
    expect(screen.getByRole("heading", { level: 3, name: "Featured Article" })).toBeInTheDocument();
    expect(within(lead).getByRole("link", { name: article.headline })).toHaveAttribute("href", `/r/${article.slug}/article`);
    expect(lead.querySelector("img")).toHaveAttribute("src", `/api/reports/${article.slug}/article/image`);
    expect(within(lead).getByText("AI-generated image")).toBeInTheDocument();
  });
});

describe("What a report means for your company", () => {
  const signedIn = { required: true, granted: true, role: "visitor", identity: { kind: "email", name: "Jane", email: "jane@acme.example" } };
  const take = {
    headline: "Northwind's lead is your opening", standing: "You sit below the leaders on price.",
    threats: ["Northwind could cut prices."], opportunities: ["Mid-sized warehouses are under-served."],
    moves: [{ title: "Price under the leader", why: "Buyers weigh cost." }, { title: "Partner on software", why: "The gap is software." }],
    slug: sampleReport.slug, company: sampleReport.company, me: "Acme", website: "acme.example", covered: false, model: "mock",
  };

  it("sends you to your account to set your company, then says what each report means for it", async () => {
    let company: { website: string; name: string } | null = null;
    const calls: string[] = [];
    vi.stubGlobal("scrollTo", () => undefined);
    Element.prototype.scrollIntoView = vi.fn() as unknown as Element["scrollIntoView"];
    handler = (url, init) => {
      calls.push(`${init?.method ?? "GET"} ${url}`);
      if (url === "/api/access") return jsonResponse(200, signedIn);
      if (url === "/api/account/company") {
        if (init?.method === "PUT") company = { website: "acme.example", name: "Acme" };
        return jsonResponse(200, company);
      }
      if (url === "/api/account")
        return jsonResponse(200, {
          account: "email:e1", kind: "email", plan: { plan: "pro", status: "active", source: "admin", period_end: null, has_customer: false },
          usage: { month: "2026-12", used: 0, limit: 3000, period: "month" }, api: true, watches: 5, billing_enabled: false,
        });
      if (url === `/api/reports/${sampleReport.slug}/for-you`) {
        if (!company) return jsonResponse(200, { status: "no_company", take: null, company: null });
        return init?.method === "POST"
          ? jsonResponse(200, { status: "ready", take, company })
          : jsonResponse(200, { status: "none", take: null, company });
      }
      if (url === `/api/reports/${sampleReport.slug}`) return jsonResponse(200, sampleReport);
      if (url === "/api/watches") return jsonResponse(200, []);
      return jsonResponse(200, sampleList);
    };
    const router = await renderAt(`/r/${sampleReport.slug}`);
    const section = await screen.findByRole("region", { name: /What does Northwind Robotics's position mean for your company/ });
    expect(within(section).queryByLabelText("Your company's website")).not.toBeInTheDocument(); // set on the account page
    const link = within(section).getByRole("link", { name: /Set your company/ });
    expect(link).toHaveAttribute("href", "/account#company");
    await userEvent.click(link);
    await waitFor(() => expect(router.state.location.pathname).toBe("/account"));
    const field = await screen.findByLabelText("Your company's website");
    await waitFor(() => expect(field).toHaveFocus());
    await userEvent.type(field, "acme.example");
    await userEvent.click(screen.getByRole("button", { name: /^Save/ }));
    await waitFor(() => expect(calls).toContain("PUT /api/account/company"));

    await act(() => router.navigate(`/r/${sampleReport.slug}`));
    const ready = await screen.findByRole("region", { name: "What This Means for Acme" });
    expect(within(ready).getByText("Price under the leader")).toBeInTheDocument();
    expect(calls).toContain(`POST /api/reports/${sampleReport.slug}/for-you`);
  });
});

describe("The Monday brief", () => {
  const signedIn = { required: true, granted: true, role: "visitor", identity: { kind: "email", name: "Ada", email: "ada@acme.example" } };
  const brief = {
    headline: "Tesla's merger changes your market", closing: "A quiet week otherwise.", week: "2026-W50",
    written_at: "2026-12-07T07:00:00Z", me: "Acme", signals: 4, model: "mock",
    items: [{ company: "Tesla", what: "Tesla filed for a merger.", why: "It could reshape pricing.", action: "Review your pricing." }],
  };

  it("invites other plans to Executive, and writes this week's for an executive", async () => {
    handler = (url) =>
      url === "/api/access" ? jsonResponse(200, signedIn) : url === "/api/brief" ? jsonResponse(200, { status: "locked", brief: null }) : jsonResponse(200, sampleList);
    await renderAt("/brief");
    expect(await screen.findByText("The Monday brief is part of the Executive plan.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /See the Executive plan/ })).toHaveAttribute("href", "/pricing?plan=executive");
    cleanup();

    handler = (url, init) =>
      url === "/api/access"
        ? jsonResponse(200, signedIn)
        : url === "/api/brief"
          ? jsonResponse(200, init?.method === "POST" ? { status: "ready", brief } : { status: "none", brief: null })
          : jsonResponse(200, sampleList);
    await renderAt("/brief");
    await userEvent.click(await screen.findByRole("button", { name: "Write this week's now" }));
    expect(await screen.findByRole("heading", { level: 2, name: brief.headline })).toBeInTheDocument();
    expect(screen.getByText("Review your pricing.")).toBeInTheDocument();
    expect(screen.getByText(/from 4 signals on the companies you track, for Acme/)).toBeInTheDocument();
  });
});

describe("The board deck", () => {
  const signedIn = { required: true, granted: true, role: "visitor", identity: { kind: "email", name: "Ada", email: "ada@acme.example" } };
  const serve = (plan: string) => {
    handler = (url) =>
      url === "/api/access"
        ? jsonResponse(200, signedIn)
        : url === "/api/account"
          ? jsonResponse(200, {
              account: "email:e1", kind: "email", plan: { plan, status: "active", source: "admin", period_end: null, has_customer: false },
              usage: { month: "2026-12", used: 0, limit: 10000, period: "month" }, api: true, watches: 25, billing_enabled: false,
            })
          : url === `/api/reports/${sampleReport.slug}`
            ? jsonResponse(200, sampleReport)
            : url === "/api/watches"
              ? jsonResponse(200, [])
              : jsonResponse(200, sampleList);
  };

  it("downloads on Pro and up, and invites Starter to Pro", async () => {
    for (const plan of ["pro", "executive"]) {
      serve(plan);
      await renderAt(`/r/${sampleReport.slug}`);
      const download = await screen.findByRole("link", { name: /^Board deck$/ });
      const excel = screen.getByRole("link", { name: /^Excel$/ });
      expect(excel).toHaveAttribute("href", `/api/reports/${sampleReport.slug}/report.xlsx`);
      expect(excel).toHaveAttribute("download");
      expect(download).toHaveAttribute("href", `/api/reports/${sampleReport.slug}/deck.pptx`);
      expect(download).toHaveAttribute("download");
      cleanup();
    }
    serve("starter");
    await renderAt(`/r/${sampleReport.slug}`);
    expect(await screen.findByRole("link", { name: /Board deck.*Pro/ })).toHaveAttribute("href", "/pricing?plan=pro");
  });
});


describe("Products and sales", () => {
  it("lists the company's products with their sales, cited, and links them from the sidebar", async () => {
    handler = (url) => (url === `/api/reports/${sampleReport.slug}` ? jsonResponse(200, sampleReport) : jsonResponse(200, sampleList));
    await renderAt(`/r/${sampleReport.slug}`);
    const section = await screen.findByRole("region", { name: /Products and Sales/ });
    const table = within(section).getByRole("table", { name: "Products and their sales" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(3);
    expect(rows[0]).toHaveTextContent("Fleet Orchestrator");
    expect(rows[0]).toHaveTextContent("$412M revenue in FY2025, up 31%");
    expect(rows[2]).toHaveTextContent("Not disclosed");
    expect(screen.getAllByRole("link", { name: "Products and Sales" }).length).toBeGreaterThan(0);
  });
});
