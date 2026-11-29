import { Link, NavLink, Outlet, ScrollRestoration } from "react-router";
import type { AccountInfo } from "../api/types";
import { useAccess } from "../hooks/useAccess";
import { useAccount } from "../hooks/useAccount";
import { ArrowRight, Lock, Shield, SignOut, User } from "./icons";
import { ReportsMenu } from "./ReportsMenu";
import { ThemeToggle } from "./ThemeToggle";
import { VersionChip } from "./VersionChip";

// Set at build time once the repo is public: VITE_REPO_URL=https://github.com/... npm run build
const REPO_URL = import.meta.env.VITE_REPO_URL as string | undefined;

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
  "inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-sm text-ink-2 transition hover:bg-surface-2 hover:text-ink";

const BADGES: Partial<Record<AccountInfo["plan"]["plan"], { label: string; title: string; paid: boolean }>> = {
  starter: { label: "Free", title: "Starter plan (free)", paid: false },
  pro: { label: "Pro", title: "Pro plan", paid: true },
  team: { label: "Team", title: "Team plan", paid: true },
  enterprise: { label: "Enterprise", title: "Enterprise plan", paid: true },
};

/** The plan of the account signed in, beside its name: Free, Pro, Team or Enterprise
 * (nothing for guests and the admin). */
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

/** Who is signed in (Google email or "Guest"), the admin panel link (admins only) and
 * sign-out (whenever a code is required). */
function AccessButtons() {
  const { required, role, identity, logout, preview } = useAccess();
  const ownAccount = identity?.kind === "google" || identity?.kind === "email";
  const { account } = useAccount(ownAccount, ownAccount ? identity.email : null);
  if (preview) {
    return (
      <Link
        to="/"
        className="inline-flex items-center gap-1.5 rounded-full bg-ink px-3 py-1.5 text-sm font-medium text-plane transition hover:opacity-90"
      >
        <Lock width={14} height={14} />
        Enter access code
      </Link>
    );
  }
  return (
    <>
      {role === "admin" && (
        <NavLink
          to="/admin"
          className={({ isActive }) => `${headerButton} ${isActive ? "bg-surface-2 text-ink" : ""}`}
        >
          <Shield />
          <span className="sr-only sm:not-sr-only">Admin</span>
        </NavLink>
      )}
      {identity && (
        <Link
          to="/account"
          title={
            identity.kind === "google"
              ? `Signed in with Google as ${identity.name} (${identity.email})`
              : identity.kind === "email"
                ? `Signed in with email as ${identity.email}`
                : "Signed in as a guest"
          }
          className="inline-flex min-w-0 items-center gap-1.5 rounded-full border border-line px-2.5 py-1 text-sm text-ink-2 transition hover:border-line-strong hover:bg-surface-2"
        >
          <User className="shrink-0" />
          <span className="sr-only">Signed in as </span>
          <span className="max-w-[11rem] truncate text-ink sm:max-w-[16rem]">
            {identity.kind === "guest" ? "Guest" : identity.email}
          </span>
          {ownAccount && <PlanBadge account={account} />}
        </Link>
      )}
      {required && (
        <button type="button" onClick={() => void logout()} className={headerButton}>
          <SignOut />
          <span className="sr-only sm:not-sr-only">Sign out</span>
        </button>
      )}
    </>
  );
}

/** Above a sample report opened without a code: what it is, and how to make your own. */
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
        <Link to="/" className="inline-flex items-center gap-1 font-medium text-accent-ink hover:underline">
          Research your own company <ArrowRight width={14} height={14} />
        </Link>
      </div>
    </div>
  );
}

export function Layout() {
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
        <div className="mx-auto flex h-14 max-w-6xl items-center justify-between gap-3 px-4 sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <Logo compact />
            <div className="hidden sm:block">
              <VersionChip />
            </div>
          </div>
          <nav className="flex min-w-0 items-center gap-1 text-sm">
            {REPO_URL && (
              <a
                href={REPO_URL}
                className="hidden rounded-full px-3 py-1.5 text-ink-2 transition hover:bg-surface-2 hover:text-ink sm:inline"
                rel="noreferrer"
              >
                Source on GitHub
              </a>
            )}
            <NavLink
              to="/pricing"
              className="hidden rounded-full px-3 py-1.5 text-ink-2 transition hover:bg-surface-2 hover:text-ink sm:inline"
            >
              Pricing
            </NavLink>
            <NavLink
              to="/docs"
              className="hidden rounded-full px-3 py-1.5 text-ink-2 transition hover:bg-surface-2 hover:text-ink sm:inline"
            >
              API
            </NavLink>
            <ReportsMenu />
            <AccessButtons />
            <ThemeToggle />
          </nav>
        </div>
      </header>
      <main id="main" className="flex-1">
        <PreviewBanner />
        <Outlet />
      </main>
      <footer data-print-hide className="border-t border-line">
        <div className="mx-auto flex max-w-6xl flex-col gap-2 px-4 py-8 text-sm text-ink-2 sm:flex-row sm:justify-between sm:px-6">
          <p>Reports are generated by AI from public web sources. Check the cited sources before relying on them.</p>
          <p className="flex gap-4">
            <Link to="/terms" className="hover:text-ink">
              Terms
            </Link>
            <Link to="/privacy" className="hover:text-ink">
              Privacy
            </Link>
            <span>LangGraph · RAG · FastAPI · React</span>
          </p>
        </div>
      </footer>
      <ScrollRestoration />
    </div>
  );
}
