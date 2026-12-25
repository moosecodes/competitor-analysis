import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, Navigate, Outlet, useLocation, useNavigate } from "react-router";
import { ACCESS_LOCKED_EVENT, ApiError, api } from "../api/client";
import type { ReportSummary, Role, VisitorIdentity } from "../api/types";
import { AccessContext, type AccessInfo } from "../hooks/useAccess";
import { resetBriefing } from "../hooks/useBriefing";
import { googleSignInUrl } from "../lib/activity";
import { AccountForms } from "./AccountForms";
import { GoogleG, User } from "./icons";
import { Logo } from "./Layout";
import { LandingPage } from "./landing/LandingPage";
import { ThemeToggle } from "./ThemeToggle";
import { SiteFooter } from "./SiteFooter";
import { usePageMeta } from "../hooks/usePageMeta";

type State =
  | { kind: "checking" }
  | { kind: "signedOut"; google: boolean; email: boolean; logins: boolean }
  | {
      kind: "open";
      required: boolean;
      role: Role | null;
      google: boolean;
      email: boolean;
      logins: boolean;
      reportEmails: boolean;
      identity: VisitorIdentity | null;
    };

const REPORT_PATH = /^\/r\/[^/]+(\/article)?\/?$/; // a sample report, or its article
const LOGIN_PATH = /^\/login\/?$/;
const SIGNUP_PATH = /^\/signup\/?$/;

/** Signed out (on purpose, or the account was deleted or its password reset elsewhere),
 * keeping which sign-ins the server offers so the log-in page can still show them. */
function signedOutFrom(state: State): State {
  return state.kind === "checking"
    ? { kind: "signedOut", google: false, email: false, logins: true }
    : { kind: "signedOut", google: state.google, email: state.email, logins: state.logins };
}

const PREVIEW: AccessInfo = { required: true, role: null, identity: null, logout: async () => {}, preview: true };

const OPEN_APP: State = {
  kind: "open",
  required: false,
  role: null,
  google: false,
  email: false,
  logins: true,
  reportEmails: false,
  identity: null,
};

const GOOGLE_FAILED = "Google sign-in didn't work. Try again.";
const GOOGLE_ERRORS: Record<string, string> = {
  cancelled: "Google sign-in was cancelled. Try again.",
  closed: "This site is in beta, and signing in is paused for now.",
};

/**
 * Keeps the app behind an account. The server enforces it (every /api route answers 401
 * without one); this only decides what to show.
 *
 * Signed out: the landing page, the sign-up page (/signup) and the log-in page (/login).
 * Anyone may sign up, with Google or an email address. A report link still opens if it's a
 * sample (featured) report: the page shows it with a prompt to make an account.
 */
export function AccessGate() {
  const location = useLocation();
  const navigate = useNavigate();
  const [state, setState] = useState<State>({ kind: "checking" });
  // Read once, on first render: how a Google sign-in went (the server sends failures to
  // /login?google=…), and the address to show without it.
  const [arrival] = useState(() => {
    const params = new URLSearchParams(location.search);
    const google = params.get("google");
    params.delete("google");
    const rest = params.toString();
    return {
      googleError: google ? (GOOGLE_ERRORS[google] ?? GOOGLE_FAILED) : null,
      cleanUrl: google ? `${location.pathname}${rest ? `?${rest}` : ""}${location.hash}` : null,
    };
  });

  const live = useRef(true);
  const check = useCallback(
    () =>
      api.getAccess().then(
        (a) => {
          if (!live.current) return;
          setState(
            a.required && !a.granted
              ? { kind: "signedOut", google: a.google ?? false, email: a.email ?? false, logins: a.logins ?? true }
              : {
                  kind: "open",
                  required: a.required,
                  role: a.role,
                  google: a.google ?? false,
                  email: a.email ?? false,
                  logins: a.logins ?? true,
                  reportEmails: a.report_emails ?? false,
                  identity: a.identity ?? null,
                },
          );
        },
        // Can't tell: show the app. If it needs an account after all, its first API call says so.
        () => live.current && setState(OPEN_APP),
      ),
    [],
  );

  useEffect(() => {
    live.current = true;
    if (arrival.cleanUrl) navigate(arrival.cleanUrl, { replace: true });
    void check();
    const signedOut = () => setState(signedOutFrom);
    window.addEventListener(ACCESS_LOCKED_EVENT, signedOut);
    return () => {
      live.current = false;
      window.removeEventListener(ACCESS_LOCKED_EVENT, signedOut);
    };
  }, [arrival, check, navigate]);

  const logout = useCallback(async () => {
    try {
      await api.logout();
    } catch (err) {
      // Already signed out (the session had ended): that's what was asked for. Anything else
      // and the session may still be valid: say so, rather than show a signed-out screen the
      // next check would undo.
      if (!(err instanceof ApiError && err.status === 401)) {
        throw new Error(
          err instanceof ApiError && err.status === 0
            ? "Couldn't reach the server to sign out. Check your connection and try again."
            : "Couldn't sign out. Try again.",
          { cause: err },
        );
      }
    }
    resetBriefing();
    setState(signedOutFrom);
    // Back to the landing page, wherever they were (a sample report would otherwise stay open,
    // and other pages would show the landing page under their own address).
    navigate("/");
    void check();
  }, [check, navigate]);

  const access = useMemo<AccessInfo>(
    () => ({
      required: state.kind === "open" && state.required,
      role: state.kind === "open" ? state.role : null,
      identity: state.kind === "open" ? state.identity : null,
      logout,
      preview: false,
      reportEmails: state.kind === "open" && state.reportEmails,
    }),
    [state, logout],
  );

  if (state.kind === "checking") return null;
  const signingUp = SIGNUP_PATH.test(location.pathname);
  if (signingUp || LOGIN_PATH.test(location.pathname)) {
    if (state.kind === "open") return <Navigate to="/" replace />;
    const Screen = signingUp ? SignUpScreen : LoginScreen;
    return (
      <Screen
        google={state.google}
        email={state.email}
        logins={state.logins}
        initialError={arrival.googleError}
        onSignedIn={() => void check()}
      />
    );
  }
  if (state.kind === "signedOut") {
    // A sample report's link works without an account (the API shows only the featured ones).
    if (REPORT_PATH.test(location.pathname)) {
      return (
        <AccessContext.Provider value={PREVIEW}>
          <Outlet />
        </AccessContext.Provider>
      );
    }
    return (
      <SignedOutLanding google={state.google} email={state.email} logins={state.logins} onSignedIn={() => void check()} />
    );
  }
  return (
    <AccessContext.Provider value={access}>
      <Outlet />
    </AccessContext.Provider>
  );
}

/** The page around the sign-up and log-in screens: logo, theme toggle, a centred column. */
function GateShell({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-dvh flex-col">
      <header className="mx-auto flex h-14 w-full max-w-6xl items-center justify-between px-4 sm:px-6">
        <Logo />
        <ThemeToggle />
      </header>
      <main id="main" className="flex flex-1 items-center justify-center px-4 pb-24 pt-10">
        <div className="w-full max-w-sm text-center">{children}</div>
      </main>
      <SiteFooter />
    </div>
  );
}

function GateIcon({ children }: { children: ReactNode }) {
  return (
    <span className="mx-auto grid size-12 place-items-center rounded-2xl border border-line bg-surface text-ink-2">
      {children}
    </span>
  );
}

/** The landing page, linking the featured reports (readable without an account) as samples,
 * with a sign-in form of its own so there's no extra page to go through. */
function SignedOutLanding({
  google,
  email,
  logins,
  onSignedIn,
}: {
  google: boolean;
  email: boolean;
  logins: boolean;
  onSignedIn: () => void;
}) {
  const [samples, setSamples] = useState<ReportSummary[]>([]);

  usePageMeta({ title: "Compete · AI Competitor Analysis in Ninety Seconds", path: "/" });
  useEffect(() => {
    let live = true;
    api.listReports().then(
      (list) => live && setSamples(list.featured),
      () => undefined, // no samples to link to; the page works without them
    );
    return () => {
      live = false;
    };
  }, []);

  return (
    <LandingPage
      samples={samples}
      signIn={
        !logins ? <InBeta /> : google || email ? <QuickSignIn google={google} email={email} onSignedIn={onSignedIn} /> : undefined
      }
    />
  );
}

/** In place of the sign-in form while sign-ins are paused (Admin → Overview): the site is in beta. */
function InBeta() {
  return (
    <section
      aria-labelledby="in-beta"
      className="mx-auto w-full max-w-md rounded-2xl border border-line bg-surface/85 p-5 text-left shadow-[0_12px_40px_-24px_rgba(0,0,0,0.35)] backdrop-blur sm:p-6 lg:mr-0 lg:ml-auto"
    >
      <p className="eyebrow">Beta</p>
      <h2 id="in-beta" className="mt-2 font-serif text-2xl font-semibold tracking-tight text-ink">
        This Site Is in Beta
      </h2>
      <p className="mt-2 text-ink-2 text-pretty">
        Signing in and new accounts are paused for now. Meanwhile, read a sample report: no account needed.
      </p>
    </section>
  );
}

/** Signing in on the landing page itself: the log-in page's Google button and email form. */
function QuickSignIn({ google, email, onSignedIn }: { google: boolean; email: boolean; onSignedIn: () => void }) {
  const [busy, setBusy] = useState(false);
  return (
    <section
      aria-labelledby="quick-sign-in"
      className="mx-auto w-full max-w-md rounded-2xl border border-line bg-surface/85 p-5 text-left shadow-[0_12px_40px_-24px_rgba(0,0,0,0.35)] backdrop-blur sm:p-6 lg:mr-0 lg:ml-auto"
    >
      <h2 id="quick-sign-in" className="font-semibold text-ink">
        Already Have an Account? Sign In
      </h2>
      <div className="mt-4 space-y-3">
        {google && <GoogleButton busy={busy} onClick={() => setBusy(true)} />}
        {google && email && <Or />}
        {email && <AccountForms disabled={busy} onSignedIn={onSignedIn} />}
      </div>
    </section>
  );
}

interface ScreenProps {
  google: boolean;
  email: boolean;
  logins: boolean;
  initialError: string | null;
  onSignedIn: () => void;
}

function GoogleButton({ busy, onClick }: { busy: boolean; onClick: () => void }) {
  return (
    <a
      href={googleSignInUrl("/")}
      onClick={onClick}
      aria-disabled={busy || undefined}
      className="inline-flex w-full items-center justify-center gap-2.5 rounded-xl border border-line-strong/70 bg-surface px-4 py-3 font-medium text-ink shadow-[0_1px_2px_rgba(0,0,0,0.04)] transition hover:bg-surface-2 aria-disabled:pointer-events-none aria-disabled:opacity-50"
    >
      <GoogleG />
      {busy ? "Opening Google…" : "Continue with Google"}
    </a>
  );
}

/** Making an account: with Google, or an email address and password. */
function SignUpScreen({ google, email, logins, initialError, onSignedIn }: ScreenProps) {
  const [busy, setBusy] = useState(false);

  usePageMeta({
    title: "Get Started",
    description: "Make a free Compete account with Google or your email: 2 AI competitor reports, no card needed.",
  });

  return (
    <GateShell>
      <GateIcon>
        <User width={20} height={20} />
      </GateIcon>
      <h1 className="mt-5 font-serif text-3xl font-semibold tracking-tight text-ink text-balance">Get Started</h1>
      {!logins ? (
        // Sign-ups are paused: the beta note, and the way back to the samples
        <>
          <div className="mt-7 text-left">
            <InBeta />
          </div>
          <p className="mt-6 text-sm text-ink-2">
            <Link to="/" className="font-medium text-accent-ink hover:underline">
              Back to the home page
            </Link>
          </p>
        </>
      ) : (
        <SignUpForms google={google} email={email} busy={busy} setBusy={setBusy} initialError={initialError} onSignedIn={onSignedIn} />
      )}
    </GateShell>
  );
}

/** The sign-up screen's forms, and what signing up means (shown while sign-ups are open). */
function SignUpForms({
  google,
  email,
  busy,
  setBusy,
  initialError,
  onSignedIn,
}: {
  google: boolean;
  email: boolean;
  busy: boolean;
  setBusy: (busy: boolean) => void;
  initialError: string | null;
  onSignedIn: () => void;
}) {
  return (
    <>
      <p className="mt-2 text-ink-2 text-pretty">
        Make a free account to research companies. Your reports stay private to you.
      </p>
      <div className="mt-7 space-y-3">
        {email && <AccountForms signUp disabled={busy} onSignedIn={onSignedIn} />}
        {google && email && <Or />}
        {google && <GoogleButton busy={busy} onClick={() => setBusy(true)} />}
      </div>

      <p role="alert" className="mt-3 min-h-5 text-sm text-critical-ink text-pretty">
        {initialError}
      </p>
      <p className="mt-2 text-xs text-ink-3 text-pretty">
        {google ? "Google shares only your name and email address with this site. " : ""}
        {email ? "Your email address is used only for your account." : ""}
      </p>
      <p className="mt-3 text-xs text-ink-3 text-pretty">
        By creating an account, you agree to the{" "}
        <Link to="/terms" className="underline underline-offset-2 hover:text-ink">
          Terms of Service
        </Link>{" "}
        and{" "}
        <Link to="/privacy" className="underline underline-offset-2 hover:text-ink">
          Privacy Policy
        </Link>
        .
      </p>
      <p className="mt-4 text-sm text-ink-2">
        Already have an account?{" "}
        <Link to="/login" className="font-medium text-accent-ink hover:underline">
          Sign In
        </Link>
      </p>
    </>
  );
}

/** Logging in to an existing account. */
function LoginScreen({ google, email, logins, initialError, onSignedIn }: ScreenProps) {
  const [busy, setBusy] = useState(false);

  usePageMeta({ title: "Sign In", noindex: true });

  return (
    <GateShell>
      <GateIcon>
        <User width={20} height={20} />
      </GateIcon>
      <h1 className="mt-5 font-serif text-3xl font-semibold tracking-tight text-ink text-balance">Sign In</h1>
      <p className="mt-2 text-ink-2 text-pretty">
        Welcome back. Sign in with the{" "}
        {google && email ? "Google account or email address" : google ? "Google account" : "email address"} you signed
        up with.
      </p>
      {!logins && (
        <p className="mt-3 rounded-xl border border-line bg-surface px-3 py-2 text-sm text-ink-2 text-pretty">
          This site is in beta, and signing in is paused for now: only the admin can sign in.
        </p>
      )}

      <div className="mt-7 space-y-3">
        {google && <GoogleButton busy={busy} onClick={() => setBusy(true)} />}
        {google && email && <Or />}
        {email && <AccountForms disabled={busy} onSignedIn={onSignedIn} />}
      </div>

      <p role="alert" className="mt-3 min-h-5 text-sm text-critical-ink text-pretty">
        {initialError}
      </p>
      <p className="mt-4 text-sm text-ink-2">
        New to Compete?{" "}
        <Link to="/signup" className="font-medium text-accent-ink hover:underline">
          Get Started
        </Link>
      </p>
    </GateShell>
  );
}

function Or() {
  return (
    <div aria-hidden className="flex items-center gap-3 py-1 text-xs text-ink-3">
      <span className="h-px flex-1 bg-line" />
      or
      <span className="h-px flex-1 bg-line" />
    </div>
  );
}
