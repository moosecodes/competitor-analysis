import { afterEach, beforeEach, describe, expect, it } from "vitest";

import type { Meta } from "../api/types";
import { initAnalytics, page, resetAnalytics, routeOf, setConsent, storedConsent, track } from "./analytics";

const META: Meta = { version: "dev", model: "m", analytics: { measurement_id: "G-TEST123" } };

function gtagScripts(): HTMLScriptElement[] {
  return [...document.querySelectorAll<HTMLScriptElement>("script[src*='googletagmanager']")];
}

/** What was queued for Google, as [command, ...args] lists. */
function sent(): unknown[][] {
  return (window.dataLayer ?? []).map((args) => Array.from(args as ArrayLike<unknown>));
}

beforeEach(() => {
  localStorage.clear();
  resetAnalytics();
  gtagScripts().forEach((s) => s.remove());
});
afterEach(() => resetAnalytics());

describe("analytics", () => {
  it("loads nothing until the visitor accepts, and nothing at all when declined", () => {
    initAnalytics(META);
    track({ name: "report_started" });
    expect(gtagScripts()).toHaveLength(0);
    expect(window.dataLayer).toBeUndefined();

    setConsent("denied");
    expect(storedConsent()).toBe("denied");
    expect(gtagScripts()).toHaveLength(0);
  });

  it("starts on accept, and on later visits without asking again", () => {
    initAnalytics(META);
    setConsent("granted");
    expect(gtagScripts()).toHaveLength(1);
    expect(gtagScripts()[0]?.src).toContain("id=G-TEST123");
    const config = sent().find((c) => c[0] === "config");
    expect(config?.[2]).toMatchObject({ send_page_view: false, allow_google_signals: false });

    resetAnalytics();
    initAnalytics(META); // a later visit: the answer is remembered
    expect(window.dataLayer).toBeDefined();
  });

  it("does nothing when the server names no property", () => {
    setConsent("granted");
    initAnalytics({ version: "dev", model: "m" });
    expect(gtagScripts()).toHaveLength(0);
  });

  it("sends routes, never a company, report or share link, and no admin pages", () => {
    expect(routeOf("/r/apple-inc")).toEqual({ path: "/r/:report", title: "Report" });
    expect(routeOf("/r/apple-inc/battlecard/Samsung")?.path).toBe("/r/:report/battlecard/:rival");
    expect(routeOf("/s/secret-token")?.path).toBe("/s/:share");
    expect(routeOf("/jobs/abc123")?.path).toBe("/jobs/:job");
    expect(routeOf("/history/42")?.path).toBe("/history/:version");
    expect(routeOf("/admin/reports")).toBeNull();
    expect(routeOf("/account/admin/users")).toBeNull(); // the panel, inside the account page
    expect(routeOf("/account")?.path).toBe("/account");
    expect(routeOf("/pricing")).toEqual({ path: "/pricing", title: "Pricing" });
    expect(routeOf("/no-such-page")?.path).toBe("/not-found");

    initAnalytics(META);
    setConsent("granted");
    page("/r/apple-inc");
    page("/admin/users");
    page("/account/admin/users");
    const views = sent().filter((c) => c[0] === "event" && c[1] === "page_view");
    const locations = views.map((v) => (v[2] as { page_location: string }).page_location);
    expect(locations.some((l) => l.endsWith("/r/:report"))).toBe(true);
    expect(JSON.stringify(sent())).not.toContain("apple-inc");
    expect(JSON.stringify(sent())).not.toContain("admin");
  });

  it("sends product events only after accepting", () => {
    initAnalytics(META);
    setConsent("granted");
    track({ name: "file_download", file: "pdf" });
    expect(sent()).toContainEqual(["event", "file_download", { file: "pdf" }]);
  });
});
