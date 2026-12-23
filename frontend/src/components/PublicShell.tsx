import type { ReactNode } from "react";
import { Link, NavLink } from "react-router";
import type { Visitor } from "../hooks/useVisitor";
import { DotBackdrop } from "./DotBackdrop";
import { Logo } from "./Layout";
import { SiteFooter } from "./SiteFooter";
import { GitHubLink } from "./GitHubLink";
import { ThemeToggle } from "./ThemeToggle";
import { Credits } from "./Credits";

const nav = ({ isActive }: { isActive: boolean }) =>
  `whitespace-nowrap rounded-full px-2 py-1.5 transition hover:bg-surface-2 hover:text-ink sm:px-3 ${isActive ? "text-ink" : "text-ink-2"}`;

/** The header's main call to action (with "Sign In" beside it) on the public pages. */
export const getStarted =
  "whitespace-nowrap rounded-full bg-ink px-3 py-1.5 text-sm font-medium text-plane transition hover:opacity-90 sm:ml-1";

/** The frame of the pages anyone can read without an account: logo, Pricing and API links, a
 * way into the app, and the theme toggle. */
export function PublicShell({
  visitor,
  footnote,
  children,
}: {
  visitor: Visitor;
  footnote: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="relative flex min-h-dvh flex-col overflow-x-clip">
      <DotBackdrop />

      <header className="relative z-10 mx-auto flex h-16 w-full max-w-6xl items-center gap-1 px-4 sm:gap-2 sm:px-6">
        <div className="flex shrink-0 items-center gap-1 sm:gap-3">
          <Logo compact />
          <nav aria-label="Main" className="flex items-center gap-0.5 text-sm">
            {/* Docs on every screen; on a phone, the footer's "API docs" instead of API. The docs
                site (frontend/docs-site) isn't part of the app, so it's a plain link the browser loads. */}
            <a href="/docs/" className={nav({ isActive: false })}>
              Docs
            </a>
            <NavLink to="/docs/api" className={(state) => `hidden sm:inline ${nav(state)}`}>
              API
            </NavLink>
            {/* on a phone, in the footer, so Sign In and Get Started fit */}
            <NavLink to="/pricing" className={(state) => `hidden sm:inline ${nav(state)}`}>
              Pricing
            </NavLink>
          </nav>
        </div>
        <div className="ml-auto flex items-center gap-0.5 text-sm">
          {visitor.signedIn ? (
            <>
              <Credits email={visitor.identity?.email ?? null} />
              <Link to="/" className="whitespace-nowrap rounded-full px-3 py-1.5 font-medium text-ink-2 transition hover:bg-surface-2 hover:text-ink">
                Open the app
              </Link>
            </>
          ) : (
            <>
              <Link to="/login" className={nav({ isActive: false })}>
                Sign In
              </Link>
              <Link to="/signup" className={getStarted}>
                Get Started
              </Link>
            </>
          )}
          <ThemeToggle />
          {/* On a phone the source link is in the footer only, so the header fits. */}
          <span className="hidden sm:contents">
            <GitHubLink />
          </span>
        </div>
      </header>

      <main id="main" className="relative z-1 flex-1">
        {children}
      </main>

      <SiteFooter note={footnote} />
    </div>
  );
}
