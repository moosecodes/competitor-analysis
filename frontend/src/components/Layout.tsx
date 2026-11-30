import { Link, NavLink, Outlet, ScrollRestoration } from "react-router";
import type { AccountInfo } from "../api/types";
import { useAccess } from "../hooks/useAccess";
import { useAccount } from "../hooks/useAccount";
import { ArrowRight, Shield, SignOut, User } from "./icons";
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
  "inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-3 py-1.5 text-sm text-ink-2 transition hover:bg-surface-2 hover:text-ink";

const BADGES: Partial<Record<AccountInfo["plan"]["plan"], { label: string; title: string; paid: boolean }>> = {
  starter: { label: "Free", title: "Starter plan (free)", paid: false },
  pro: { label: "Pro", title: "Pro plan", paid: true },
  team: { label: "Team", title: "Team plan", paid: true },
  enterprise: { label: "Enterprise", title: "Enterprise plan", paid: true },
};

/** The plan of the account signed in, beside its name: Free, Pro, Team or Enterprise. */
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
      <span className="sr-only sm:not-sr-only">Sign out</span>
    </button>
  );
}

/** Who is signed in (their email address) with their plan, and the admin panel link (admins only). */
function AccountLinks() {
  const { role, identity, preview } = useAccess();
  const { account } = useAccount(identity !== null, identity?.email ?? null);
  if (preview) return null;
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
        {/* Three columns: the logo on the left, the links centred, sign-out and the theme on the
            right. On wide screens the side columns share the leftover width equally, so the links
            sit at the exact centre; narrower, they're centred in the space between the two ends. */}
        <div className="mx-auto flex h-14 max-w-6xl items-center gap-2 px-4 sm:gap-3 sm:px-6 xl:grid xl:grid-cols-[1fr_auto_1fr]">
          <div className="flex shrink-0 items-center gap-3 justify-self-start">
            <Logo compact />
            <AdminVersionChip />
          </div>
          <nav aria-label="Main" className="flex min-w-0 flex-1 items-center justify-center gap-1 text-sm">
            {REPO_URL && (
              <a
                href={REPO_URL}
                className="hidden rounded-full px-3 py-1.5 text-ink-2 transition hover:bg-surface-2 hover:text-ink md:inline"
                rel="noreferrer"
              >
                Source on GitHub
              </a>
            )}
            <NavLink
              to="/pricing"
              className="hidden rounded-full px-3 py-1.5 text-ink-2 transition hover:bg-surface-2 hover:text-ink md:inline"
            >
              Pricing
            </NavLink>
            <NavLink
              to="/docs"
              className="hidden rounded-full px-3 py-1.5 text-ink-2 transition hover:bg-surface-2 hover:text-ink md:inline"
            >
              API
            </NavLink>
            <ReportsMenu />
            <AccountLinks />
          </nav>
          <div className="flex shrink-0 items-center gap-1 justify-self-end text-sm">
            <SessionButtons />
            <ThemeToggle />
          </div>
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
