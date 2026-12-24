import type { Meta } from "../api/types";

/**
 * Google Analytics, only for visitors who say yes. The server names the property in /api/meta
 * (GA_MEASUREMENT_ID; none: off, and nothing here does anything). Until a visitor accepts in the
 * banner (components/ConsentBanner.tsx), Google's script isn't loaded and no cookie is set;
 * declining is remembered, and so is accepting, in this browser. Cookie settings in the footer
 * reopens the choice; turning it off stops sending and deletes Google's cookies.
 *
 * What's sent: page views, and a few product events (`track`): sign-up, a report started and
 * finished, a battlecard opened, a download, checkout started. Never a company's name, an email,
 * a report's contents or a share link: paths are sent as their route (/r/:report, /s/:share),
 * page titles as the route's name, and an event's details are only the kind of thing it was.
 * Admin pages aren't sent. Google signals and ad personalisation are off.
 */

export type Consent = "granted" | "denied";

const KEY = "compete.analytics-consent";
const CHANGED = "compete:analytics-consent";

type Gtag = (...args: unknown[]) => void;
declare global {
  interface Window {
    dataLayer?: unknown[];
    gtag?: Gtag;
  }
}

let measurementId: string | null = null;
let started = false;

/** The measurement id the server gave, or null: analytics off. */
export function analyticsId(meta: Meta | null): string | null {
  const id = meta?.analytics?.measurement_id;
  return id && /^G-[A-Z0-9]+$/.test(id) ? id : null;
}

export function storedConsent(): Consent | null {
  try {
    const value = window.localStorage.getItem(KEY);
    return value === "granted" || value === "denied" ? value : null;
  } catch {
    return null; // storage blocked: ask again next time, and send nothing meanwhile
  }
}

/** Saves the visitor's choice and acts on it: starts analytics, or stops it. */
export function setConsent(consent: Consent): void {
  try {
    window.localStorage.setItem(KEY, consent);
  } catch {
    // storage blocked: the choice holds for this page only
  }
  if (consent === "granted") start();
  else stop();
  window.dispatchEvent(new CustomEvent(CHANGED, { detail: consent }));
}

/** Asks again: the footer's Cookie settings. */
export function reopenConsent(): void {
  window.dispatchEvent(new CustomEvent(CHANGED, { detail: null }));
}

export function onConsentChange(listener: (consent: Consent | null) => void): () => void {
  const handler = (e: Event) => listener((e as CustomEvent<Consent | null>).detail);
  window.addEventListener(CHANGED, handler);
  return () => window.removeEventListener(CHANGED, handler);
}

/** Called once /api/meta answers: remembers the property, and starts if the visitor said yes before. */
export function initAnalytics(meta: Meta | null): void {
  measurementId = analyticsId(meta);
  if (measurementId && storedConsent() === "granted") start();
}

function gtag(...args: unknown[]): void {
  window.gtag?.(...args);
}

function start(): void {
  if (!measurementId) return;
  if (started) {
    gtag("consent", "update", { analytics_storage: "granted" });
    page(window.location.pathname);
    return;
  }
  started = true;
  window.dataLayer = window.dataLayer ?? [];
  // gtag.js reads its queue as `arguments` objects, as Google's own snippet pushes them
  window.gtag = function () {
    // eslint-disable-next-line prefer-rest-params
    window.dataLayer!.push(arguments);
  };
  gtag("consent", "default", { analytics_storage: "granted", ad_storage: "denied", ad_user_data: "denied", ad_personalization: "denied" });
  gtag("js", new Date());
  gtag("config", measurementId, {
    send_page_view: false, // sent by `page`, with the path as its route
    allow_google_signals: false,
    allow_ad_personalization_signals: false,
    ...where(window.location.pathname),
  });
  const script = document.createElement("script");
  script.async = true;
  script.src = `https://www.googletagmanager.com/gtag/js?id=${encodeURIComponent(measurementId)}`;
  document.head.appendChild(script);
  page(window.location.pathname);
}

function stop(): void {
  if (started) gtag("consent", "update", { analytics_storage: "denied" });
  // Google's cookies (_ga, _ga_<id>), on this host and the site's parent domain
  const host = window.location.hostname;
  const domains = ["", host, `.${host}`, `.${host.split(".").slice(-2).join(".")}`];
  for (const name of document.cookie.split(";").map((c) => (c.split("=")[0] ?? "").trim())) {
    if (name !== "_ga" && !name.startsWith("_ga_")) continue;
    for (const domain of domains) {
      document.cookie = `${name}=; Max-Age=0; path=/${domain ? `; domain=${domain}` : ""}`;
    }
  }
}

function sending(): boolean {
  return started && measurementId !== null && storedConsent() === "granted";
}

/** A route, as it's sent: no company, report, job or share link in it. */
export function routeOf(pathname: string): { path: string; title: string } | null {
  const parts = pathname.split("/").filter(Boolean);
  const [first, second, third] = parts;
  // The admin panel is never sent: at /account/admin, and at /admin from before it moved there.
  if (first === "admin" || (first === "account" && second === "admin")) return null;
  if (!first) return { path: "/", title: "Home" };
  if (first === "r" && second) {
    if (third === "battlecard") return { path: "/r/:report/battlecard/:rival", title: "Battlecard" };
    if (third === "article") return { path: "/r/:report/article", title: "Article" };
    return { path: "/r/:report", title: "Report" };
  }
  if (first === "jobs") return { path: "/jobs/:job", title: "Report in progress" };
  if (first === "s") return { path: "/s/:share", title: "Shared report" };
  if (first === "history" && second) return { path: "/history/:version", title: "Report version" };
  const known: Record<string, string> = {
    pricing: "Pricing",
    quality: "Accuracy",
    docs: "API docs",
    terms: "Terms of Service",
    privacy: "Privacy Policy",
    signup: "Get Started",
    login: "Sign in",
    history: "History",
    stories: "Stories",
    brief: "Brief",
    keys: "API keys",
    signals: "Signals",
    account: "Account",
  };
  const title = known[first];
  return title ? { path: `/${first}${first === "docs" ? "/api" : ""}`, title } : { path: "/not-found", title: "Not found" };
}

function where(pathname: string): Record<string, string> {
  const route = routeOf(pathname);
  if (!route) return {};
  return { page_location: `${window.location.origin}${route.path}`, page_title: route.title, page_referrer: "" };
}

let lastPath: string | null = null;

/** A page view, on the first load and on every move inside the app (main.tsx). */
export function page(pathname: string): void {
  if (!sending()) return;
  const route = routeOf(pathname);
  if (!route || route.path === lastPath) return;
  lastPath = route.path;
  const fields = where(pathname);
  gtag("set", fields); // so any event Google sends itself carries the route, not the address
  gtag("event", "page_view", fields);
}

export type ProductEvent =
  | { name: "sign_up"; method: "email" }
  | { name: "report_started" }
  | { name: "report_finished" }
  | { name: "battlecard_opened" }
  | { name: "file_download"; file: "pdf" | "excel" | "slides" | "battlecard_pdf" }
  | { name: "begin_checkout"; plan: string; billing: string };

/** A product event; nothing unless the visitor said yes. */
export function track(event: ProductEvent): void {
  if (!sending()) return;
  const { name, ...details } = event;
  gtag("event", name, details);
}

/** For tests: forget the property and whether the script was started. */
export function resetAnalytics(): void {
  measurementId = null;
  started = false;
  lastPath = null;
  delete window.gtag;
  delete window.dataLayer;
}
