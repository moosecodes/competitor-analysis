import { Link, NavLink, Outlet, ScrollRestoration, useLocation } from "react-router";
import type { AccountInfo } from "../api/types";
import { useAccess } from "../hooks/useAccess";
import { useAccount } from "../hooks/useAccount";
import { useBriefing } from "../hooks/useBriefing";
import { Ticker } from "./Ticker";
import { Credits } from "./Credits";
import { DotBackdrop } from "./DotBackdrop";
import { GitHubLink } from "./GitHubLink";
import { ArrowRight, Shield, SignOut, User } from "./icons";
import { ThemeToggle } from "./ThemeToggle";
import { VersionChip } from "./VersionChip";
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
      <span className={compact ? "sr-only sm:not-sr-only" : undefined}>Compete</span>
    </Link>
  );
}

const headerButton =
  "inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-3 py-1.5 text-sm text-ink-2 transition hover:bg-surface-2 hover:text-ink";

const BADGES: Partial<Record<AccountInfo["plan"]["plan"], { label: string; title: string; paid: boolean }>> = {
  starter: { label: "Free", title: "Starter plan (free)", paid: false },
  pro: { label: "Pro", title: "Pro plan", paid: true },
  team: { label: "Team", title: "Team plan", paid: true },
  enterprise: { label: "Enterprise", title: "Enterprise plan", paid: true },
};

/** The plan of the account signed in, beside its name: Free, Team or Enterprise. Not on Pro (the
 * plan most people pay for needs no chip), nor for the admin, whose own plan isn't what they use
 * the site as. */
function PlanBadge({ account, admin }: { account: AccountInfo | null; admin: boolean }) {
  const plan = account?.plan?.plan;
  const badge = BADGES[plan as AccountInfo["plan"]["plan"]];
  if (!badge || admin || plan === "pro") return null;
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
  return (
    <button type="button" onClick={() => void logout()} className={headerButton}>
      <SignOut />
      <span className="sr-only lg:not-sr-only lg:whitespace-nowrap">Sign out</span>
    </button>
  );
}

/** Where Upgrade leads, if anywhere: the plans from Starter and Pro, Enterprise from Team (for the
 * team's owner: members don't choose the plan); nothing on Enterprise, or for the admin. */
function upgradeTo(account: AccountInfo | null, admin: boolean): { to: string; label: string; title: string } | null {
  const plan = account?.plan?.plan;
  if (admin || !plan || account?.kind === "open" || plan === "enterprise") return null;
  if (plan === "team") {
    if (account?.plan.source === "team") return null;
    return { to: "/pricing?plan=enterprise", label: "Upgrade to Enterprise", title: "No report limit, up to 100 people, team admins" };
  }
  return { to: "/pricing", label: "Upgrade", title: plan === "starter" ? "See Pro and Team" : "See the plans" };
}

/** Who is signed in (their email address) with their plan, Upgrade (see upgradeTo), and the
 * admin panel link (admins only). */
function AccountLinks() {
  const { role, identity, preview } = useAccess();
  const { account } = useAccount(identity !== null, identity?.email ?? null);
  if (preview) return null;
  const admin = role === "admin";
  const upgrade = identity ? upgradeTo(account, admin) : null;
  return (
    <>
      {role === "admin" && (
        <NavLink
          to="/admin"
          className={({ isActive }) => `${headerButton} ${isActive ? "bg-surface-2 text-ink" : ""}`}
        >
          <Shield />
          <span className="sr-only lg:not-sr-only lg:whitespace-nowrap">Admin</span>
        </NavLink>
      )}
      {upgrade && (
        <Link
          to={upgrade.to}
          title={upgrade.title}
          aria-label={upgrade.label}
          className="hidden shrink-0 items-center whitespace-nowrap rounded-full bg-linear-to-br from-cta to-cta-deep px-3.5 py-1.5 text-sm font-semibold text-on-fill shadow-sm transition hover:brightness-110 sm:inline-flex"
        >
          {upgrade.label === "Upgrade to Enterprise" ? (
            // the header is tight below xl: "Enterprise" there (aria-label says it all)
            <>
              <span className="hidden xl:inline">Upgrade to&nbsp;</span>Enterprise
            </>
          ) : (
            upgrade.label
          )}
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
          <PlanBadge account={account} admin={admin} />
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

/** The release and model, for admins only (and on a local copy run without accounts). */
function AdminVersionChip() {
  const { required, role } = useAccess();
  if (required && role !== "admin") return null;
  return (
    <div className="hidden lg:block">
      <VersionChip />
    </div>
  );
}

/** The pages with the dotted backdrop of the public pages: the home page and report pages. */
const BACKDROP = /^\/(?:r\/[^/]+(?:\/battlecard\/[^/]+)?)?$/;

export function Layout() {
  const withBackdrop = BACKDROP.test(useLocation().pathname);
  const { required, identity, preview, role } = useAccess();
  const signedIn = required && identity !== null && !preview;
  // Signals are a paid feature: Starter accounts don't get the link (the admin always does).
  const { account } = useAccount(signedIn, identity?.email ?? null);
  const withSignals = role === "admin" || (account?.tracked ?? 0) > 0;
  // The ticker under the header, on signed-in pages (backend/app/briefing.py)
  const briefing = useBriefing(signedIn ? identity.email : null);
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
        {/* The logo and the site's links on the left; on the right, the admin panel (admins),
            who is signed in with their plan, sign-out, the theme and the source on GitHub. */}
        <div className="mx-auto flex h-14 max-w-6xl items-center gap-2 px-4 sm:gap-3 sm:px-6">
          {/* The left side never shrinks (its links appear only where they fit); the right side
              does, by truncating the email address, so the two never overlap. */}
          <div className="flex shrink-0 items-center gap-1 sm:gap-3">
            <Logo compact />
            <AdminVersionChip />
            <nav aria-label="Main" className="flex items-center gap-1 whitespace-nowrap text-sm">
              {required && identity && !preview && (
                // the home page's list of your reports
                <Link
                  to="/#my-reports"
                  className="hidden rounded-full px-3 py-1.5 text-ink-2 transition hover:bg-surface-2 hover:text-ink md:inline"
                >
                  My Reports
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
              {!(required && identity && !preview) && (
                // signed in, the plans are behind Upgrade on the right instead
                <NavLink
                  to="/pricing"
                  className="hidden rounded-full px-3 py-1.5 text-ink-2 transition hover:bg-surface-2 hover:text-ink md:inline"
                >
                  Pricing
                </NavLink>
              )}
              <NavLink
                to="/docs"
                className="hidden rounded-full px-3 py-1.5 text-ink-2 transition hover:bg-surface-2 hover:text-ink lg:inline"
              >
                API
              </NavLink>
            </nav>
          </div>
          <div className="ml-auto flex min-w-0 items-center gap-1 text-sm">
            <AccountLinks />
            <SessionButtons />
            <ThemeToggle />
            <GitHubLink />
          </div>
        </div>
      </header>
      {briefing && <Ticker items={briefing.ticker} />}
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
