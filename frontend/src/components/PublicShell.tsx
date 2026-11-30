import type { ReactNode } from "react";
import { Link, NavLink } from "react-router";
import type { Visitor } from "../hooks/useVisitor";
import { Logo } from "./Layout";
import { ThemeToggle } from "./ThemeToggle";

const nav = ({ isActive }: { isActive: boolean }) =>
  `whitespace-nowrap rounded-full px-2 py-1.5 transition hover:bg-surface-2 hover:text-ink sm:px-3 ${isActive ? "text-ink" : "text-ink-2"}`;

/** The header's main call to action (with "Sign In" beside it) on the public pages. */
export const getStarted =
  "ml-1 whitespace-nowrap rounded-full bg-ink px-3 py-1.5 text-sm font-medium text-plane transition hover:opacity-90";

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
      <div aria-hidden className="pointer-events-none absolute inset-x-0 top-0 h-[40rem] overflow-hidden">
        <div className="landing-grid absolute inset-0" />
        <div className="absolute -top-48 left-1/2 size-[40rem] -translate-x-1/2 rounded-full bg-accent/15 blur-[120px]" />
      </div>

      <header className="relative z-10 mx-auto flex h-16 w-full max-w-6xl items-center justify-between gap-2 px-4 sm:px-6">
        <Logo compact />
        <nav className="flex items-center gap-0.5 text-sm">
          <NavLink to="/pricing" className={nav}>
            Pricing
          </NavLink>
          <NavLink to="/docs" className={nav}>
            API
          </NavLink>
          {visitor.signedIn ? (
            <Link to="/" className="rounded-full px-3 py-1.5 font-medium text-ink-2 transition hover:bg-surface-2 hover:text-ink">
              Open the app
            </Link>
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
        </nav>
      </header>

      <main id="main" className="relative z-1 flex-1">
        {children}
      </main>

      <footer className="relative z-1 border-t border-line">
        <div className="mx-auto flex max-w-6xl flex-col gap-2 px-4 py-8 text-sm text-ink-2 sm:flex-row sm:justify-between sm:px-6">
          <p>{footnote}</p>
          <span className="flex gap-4">
            <Link to="/terms" className="hover:text-ink">
              Terms
            </Link>
            <Link to="/privacy" className="hover:text-ink">
              Privacy
            </Link>
            <Link to="/" className="hover:text-ink">
              Compete home
            </Link>
          </span>
        </div>
      </footer>
    </div>
  );
}
