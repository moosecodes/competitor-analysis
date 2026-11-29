import type { AccessEventKind } from "../api/types";

export const EVENT_LABEL: Record<AccessEventKind, string> = {
  login: "Signed in",
  google: "Signed in with Google",
  email: "Signed in with email",
  guest: "Continued as guest",
  visit: "Opened the site",
  view_report: "Viewed a report",
  generate: "Generated a report",
  logout: "Signed out",
  failed: "Wrong code",
};

/** "Chrome on macOS" from a user-agent string; good enough to tell visitors apart. */
export function describeAgent(ua: string): string {
  if (!ua) return "Unknown";
  if (/bot|crawl|spider|curl|python|httpx|wget/i.test(ua)) return "Bot or script";
  const browser = /Edg\//.test(ua)
    ? "Edge"
    : /OPR\//.test(ua)
      ? "Opera"
      : /Firefox\//.test(ua)
        ? "Firefox"
        : /Chrome\//.test(ua)
          ? "Chrome"
          : /Safari\//.test(ua)
            ? "Safari"
            : "Browser";
  const os = /iPhone|iPad/.test(ua)
    ? "iOS"
    : /Android/.test(ua)
      ? "Android"
      : /Mac OS X|Macintosh/.test(ua)
        ? "macOS"
        : /Windows/.test(ua)
          ? "Windows"
          : /Linux/.test(ua)
            ? "Linux"
            : null;
  return os ? `${browser} on ${os}` : browser;
}

const timeFormat = new Intl.DateTimeFormat(undefined, {
  month: "short",
  day: "numeric",
  hour: "numeric",
  minute: "2-digit",
});

export function formatDateTime(iso: string): string {
  return timeFormat.format(new Date(iso));
}

/** Where "Continue with Google" goes: the server redirects to Google and back to `next`. */
export function googleSignInUrl(next: string): string {
  return `/api/access/google?next=${encodeURIComponent(next)}`;
}

/** The sign-in link for a code: opening it unlocks the site. */
export function codeLink(code: string): string {
  return `${window.location.origin}/?code=${encodeURIComponent(code)}`;
}

/** Copies text, falling back to a hidden textarea where the Clipboard API is blocked. */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.append(area);
    area.select();
    try {
      return document.execCommand("copy");
    } catch {
      return false;
    } finally {
      area.remove();
    }
  }
}
