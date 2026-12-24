import { useState } from "react";
import { Link, NavLink, Outlet, ScrollRestoration, useLocation } from "react-router";
import type { AccountInfo } from "../api/types";
import { useAccess } from "../hooks/useAccess";
import { useAccount } from "../hooks/useAccount";
import { useBriefing } from "../hooks/useBriefing";
import { upgradeTo } from "../lib/plans";
import { Ticker } from "./Ticker";
import { Credits } from "./Credits";
import { DotBackdrop } from "./DotBackdrop";
import { GitHubLink } from "./GitHubLink";
import { ArrowRight, Shield, SignOut, User } from "./icons";
import { ThemeToggle } from "./ThemeToggle";
import { SiteFooter } from "./SiteFooter";


/** `compact`: just the mark on phones (the app header needs the room for who's signed in). */
export function Logo({ compact = false }: { compact?: boolean }) {
  return (
    <Link to="/" className="group inline-flex shrink-0 items-center gap-2.5 font-semibold tracking-tight text-ink">
      <svg width="26" height="26" viewBox="0 0 32 32" aria-hidden>
        <rect width="32" height="32" rx="8" className="fill-ink" />
        <circle cx="12" cy="16" r="5" className="fill-accent" />
        <circle cx="21" cy="11" r="3" className="fill-other" />
        <circle cx="22" cy="21" r="3" className="fill-rival" />
      </svg>
      <span className={compact ? "sr-only sm:not-sr-only" : undefined}>Competitor Analysis</span>
    </Link>
  );
}

const headerButton =
  "inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-3 py-1.5 text-sm text-ink-2 transition hover:bg-surface-2 hover:text-ink";

const BADGES: Partial<Record<AccountInfo["plan"]["plan"], { label: string; title: string; paid: boolean }>> = {
  starter: { label: "Free", title: "Starter plan (free)", paid: false },
  pro: { label: "Pro", title: "Pro plan", paid: true },
  executive: { label: "Executive", title: "Executive plan", paid: true },
  team: { label: "Team", title: "Team plan", paid: true },
  enterprise: { label: "Enterprise", title: "Enterprise plan", paid: true },
};

/** The plan of the account signed in, beside its name: Free, Pro, Team or Enterprise, for
 * everyone (the admin too: their own account's plan). */
function PlanBadge({ account }: { account: AccountInfo | null }) {
  const badge = BADGES[account?.plan?.plan as AccountInfo["plan"]["plan"]];
  if (!badge) return null;
  return (
    <span
      data-testid="plan-badge"
      title={badge.title}
      className={`shrink-0 rounded-full px-1.5 py-px text-[0.7rem] font-semibold uppercase tracking-wide ${
        badge.paid ? "bg-accent text-on-fill" : "border border-line-strong text-ink-2"
      }`}
    >
      <span className="sr-only">, </span>
      {badge.label}
      <span className="sr-only"> plan</span>
    </span>
  );
}

/** The admin panel, for admins only: just before sign-out. */
function AdminLink() {
  const { role, preview } = useAccess();
  if (preview || role !== "admin") return null;
  return (
    <NavLink to="/admin" className={({ isActive }) => `${headerButton} ${isActive ? "bg-surface-2 text-ink" : ""}`}>
      <Shield />
      <span className="sr-only lg:not-sr-only lg:whitespace-nowrap">Admin</span>
    </NavLink>
  );
}

/** The header's right end: sign-out (whenever accounts are set up), or Sign In and Get
 * Started on a sample report opened without an account. */
function SessionButtons() {
  const { required, logout, preview } = useAccess();
  if (preview) {
    return (
      <>
        <Link to="/login" className={headerButton}>
          Sign In
        </Link>
        <Link
          to="/signup"
          className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-full bg-ink px-3 py-1.5 text-sm font-medium text-plane transition hover:opacity-90"
        >
          Get Started
        </Link>
      </>
    );
  }
  if (!required) return null;
  return <SignOutButton logout={logout} />;
}

/** Sign out, and if the server couldn't be told, say so (the session may still be valid). */
function SignOutButton({ logout }: { logout: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function signOut() {
    setBusy(true);
    setError(null);
    try {
      await logout();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't sign out. Try again.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <button type="button" onClick={() => void signOut()} disabled={busy} className={headerButton}>
        <SignOut />
        <span className="sr-only lg:not-sr-only lg:whitespace-nowrap">Sign out</span>
      </button>
      {error && (
        <span
          role="alert"
          className="fixed right-4 top-16 z-50 w-64 rounded-lg border border-line bg-surface p-3 text-sm text-critical-ink shadow-lg"
        >
          {error}
        </span>
      )}
    </>
  );
}

/** Who is signed in (their email address) with their plan, and Upgrade (Starter only: a paid
 * plan's upgrade is on the Account page, see upgradeTo). */
function AccountLinks() {
  const { role, identity, preview } = useAccess();
  const { account } = useAccount(identity !== null, identity?.email ?? null);
  if (preview) return null;
  const admin = role === "admin";
  const upgrade = identity && account?.plan?.plan === "starter" ? upgradeTo(account, admin) : null;
  return (
    <>
      {upgrade && (
        <Link
          to={upgrade.to}
          title={upgrade.title}
          aria-label={upgrade.label}
          className="hidden shrink-0 items-center whitespace-nowrap rounded-full bg-linear-to-br from-cta to-cta-deep glow px-3.5 py-1.5 text-sm font-semibold text-on-fill shadow-sm transition hover:brightness-110 sm:inline-flex"
        >
          {upgrade.label}
        </Link>
      )}
      {identity && <Credits email={identity.email} />}
      {identity && (
        <Link
          to="/account"
          title={
            identity.kind === "google"
              ? `Signed in with Google as ${identity.name} (${identity.email})`
              : `Signed in with email as ${identity.email}`
          }
          className="inline-flex min-w-0 items-center gap-1.5 rounded-full border border-line px-2.5 py-1 text-sm text-ink-2 transition hover:border-line-strong hover:bg-surface-2"
        >
          <User className="shrink-0" />
          <span className="sr-only">Signed in as </span>
          <span className="max-w-[11rem] truncate text-ink sm:max-w-[16rem]">{identity.email}</span>
          <PlanBadge account={account} />
        </Link>
      )}
    </>
  );
}

/** Above a sample report opened without an account: what it is, and how to make your own. */
function PreviewBanner() {
  const { preview } = useAccess();
  if (!preview) return null;
  return (
    <div data-print-hide className="border-b border-line bg-accent-soft/60">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-x-4 gap-y-1 px-4 py-2.5 text-sm sm:px-6">
        <p className="text-ink">
          <span className="font-semibold">Sample report.</span>{" "}
          <span className="text-ink-2">Written end to end by the agents, from live web research.</span>
        </p>
        <Link to="/signup" className="inline-flex items-center gap-1 font-medium text-accent-ink hover:underline">
          Research your own company <ArrowRight width={14} height={14} />
        </Link>
      </div>
    </div>
  );
}

/** The briefing ticker under the header: off for now (set true to bring it back). */
const SHOW_TICKER = false;

/** The pages with the dotted backdrop of the public pages: the home page and report pages. */
const BACKDROP = /^\/(?:r\/[^/]+(?:\/battlecard\/[^/]+)?)?$/;

export function Layout() {
  const withBackdrop = BACKDROP.test(useLocation().pathname);
  const { required, identity, preview, role } = useAccess();
  const signedIn = required && identity !== null && !preview;
  // Signals are a paid feature: Starter accounts don't get the link (the admin always does).
  const { account } = useAccount(signedIn, identity?.email ?? null);
  const withSignals = role === "admin" || (account?.tracked ?? 0) > 0;
  // The ticker under the header, on signed-in pages (backend/app/briefing.py): hidden for now
  const briefing = useBriefing(SHOW_TICKER && signedIn ? identity.email : null);
  return (
    <div className="flex min-h-dvh flex-col">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-lg focus:bg-surface focus:px-4 focus:py-2"
      >
        Skip to content
      </a>
      <header
        data-print-hide
        className="sticky top-0 z-30 border-b border-line/70 bg-plane/85 backdrop-blur supports-[backdrop-filter]:bg-plane/70"
      >
        {/* The logo and the site's links on the left; on the right, who is signed in with
            their plan, the admin panel (admins), sign-out, the theme and the source on GitHub. */}
        <div className="mx-auto flex h-14 max-w-6xl items-center gap-2 px-4 sm:gap-3 sm:px-6">
          {/* The left side never shrinks (its links appear only where they fit); the right side
              does, by truncating the email address, so the two never overlap. */}
          <div className="flex shrink-0 items-center gap-1 sm:gap-3">
            <Logo compact />
            <nav aria-label="Main" className="flex items-center gap-1 whitespace-nowrap text-sm">
              {/* on every screen. The docs site (frontend/docs-site) isn't part of the app: the
                  browser loads it */}
              <a
                href="/docs/"
                className="rounded-full px-2 py-1.5 text-ink-2 transition hover:bg-surface-2 hover:text-ink sm:px-3"
              >
                Docs
              </a>
              <NavLink
                to="/docs/api"
                className="hidden rounded-full px-3 py-1.5 text-ink-2 transition hover:bg-surface-2 hover:text-ink lg:inline"
              >
                API
              </NavLink>
              {!(required && identity && !preview) && (
                // signed in, the plans are behind Upgrade on the right instead
                <NavLink
                  to="/pricing"
                  className="hidden rounded-full px-3 py-1.5 text-ink-2 transition hover:bg-surface-2 hover:text-ink md:inline"
                >
                  Pricing
                </NavLink>
              )}
              {required && identity && !preview && (
                // the home page's list of your reports
                <Link
                  to="/#my-reports"
                  className="hidden rounded-full px-3 py-1.5 text-ink-2 transition hover:bg-surface-2 hover:text-ink md:inline"
                >
                  Reports
                </Link>
              )}
              {signedIn && withSignals && (
                <NavLink
                  to="/signals"
                  className={({ isActive }) =>
                    `hidden rounded-full px-3 py-1.5 transition hover:bg-surface-2 hover:text-ink md:inline ${isActive ? "bg-surface-2 text-ink" : "text-ink-2"}`
                  }
                >
                  Signals
                </NavLink>
              )}
            </nav>
          </div>
          <div className="ml-auto flex min-w-0 items-center gap-1 text-sm">
            <AccountLinks />
            <AdminLink />
            <SessionButtons />
            <ThemeToggle />
            {/* On a phone the source link is in the footer only, so the header fits. */}
            <span className="hidden sm:contents">
              <GitHubLink />
            </span>
          </div>
        </div>
      </header>
      {SHOW_TICKER && briefing && <Ticker items={briefing.ticker} />}
      <main id="main" className="relative flex-1 overflow-x-clip">
        {withBackdrop && <DotBackdrop />}
        {/* positioned without a z-index: above the dots, with no stacking context of its own
            (so dialogs and sticky parts layer against the header as before) */}
        <div className="relative">
          <PreviewBanner />
          <Outlet />
        </div>
      </main>
      <SiteFooter />
      <ScrollRestoration />
    </div>
  );
}
