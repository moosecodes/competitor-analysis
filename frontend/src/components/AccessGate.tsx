import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link, Navigate, Outlet, useLocation, useNavigate } from "react-router";
import { ACCESS_LOCKED_EVENT, api, ApiError } from "../api/client";
import type { ReportSummary, Role, VisitorIdentity } from "../api/types";
import { AccessContext, type AccessInfo } from "../hooks/useAccess";
import { googleSignInUrl } from "../lib/activity";
import { AccountForms } from "./AccountForms";
import { ArrowRight, GoogleG, Lock, User } from "./icons";
import { Logo } from "./Layout";
import { LandingPage } from "./landing/LandingPage";
import { ThemeToggle } from "./ThemeToggle";

type State =
  | { kind: "checking" }
  | { kind: "locked"; error?: string; google?: boolean; email?: boolean }
  | {
      kind: "open";
      required: boolean;
      role: Role | null;
      google: boolean;
      email: boolean;
      reportEmails: boolean;
      identity: VisitorIdentity | null;
    };

const REPORT_PATH = /^\/r\/[^/]+\/?$/;
const LOGIN_PATH = /^\/login\/?$/;
/** Locked again (signed out, or the session ended), keeping which sign-ins the server offers so
 * the login screen can still show them. */
function lockedFrom(state: State): State {
  return state.kind === "checking" ? { kind: "locked" } : { kind: "locked", google: state.google, email: state.email };
}

const PREVIEW: AccessInfo = { required: true, role: null, identity: null, logout: async () => {}, preview: true };

const OPEN_APP: State = {
  kind: "open",
  required: false,
  role: null,
  google: false,
  email: false,
  reportEmails: false,
  identity: null,
};

const GOOGLE_FAILED = "Google sign-in didn't work. Try again, or continue as a guest.";
const GOOGLE_ERRORS: Record<string, string> = {
  cancelled: "Google sign-in was cancelled. Try again, or continue as a guest.",
  unknown: "There's no Compete account for that Google account yet. Get started with an access code to make one.",
};

/**
 * Keeps the app behind an access code. The server enforces it (every /api route answers
 * 401 without a session); this only decides whether to show the app or the lock screen.
 *
 * A sign-in link (/?code=…, from the admin panel) unlocks straight away; the code is then
 * dropped from the address bar.
 *
 * Without a code, a report link still opens if it's a sample (featured) report: the page
 * shows it with a prompt to enter a code. Anything else shows the landing page.
 *
 * After the code, a visitor is asked who they are (when Google or email sign-in is set up
 * on the server): Google, an email-and-password account, or guest. The admin isn't asked.
 */
export function AccessGate() {
  const location = useLocation();
  const navigate = useNavigate();
  const [state, setState] = useState<State>({ kind: "checking" });
  // Read once, on first render: a sign-in link's code, how a Google sign-in went, and the
  // address to show without them.
  const [arrival] = useState(() => {
    const params = new URLSearchParams(location.search);
    const code = params.get("code");
    const google = params.get("google");
    params.delete("code");
    params.delete("google");
    const rest = params.toString();
    return {
      code,
      googleError: google ? (GOOGLE_ERRORS[google] ?? GOOGLE_FAILED) : null,
      cleanUrl: code || google ? `${location.pathname}${rest ? `?${rest}` : ""}${location.hash}` : null,
    };
  });

  const live = useRef(true);
  const check = useCallback(
    (error?: string) =>
      api.getAccess().then(
        (a) => {
          if (!live.current) return;
          setState(
            a.required && !a.granted
              ? { kind: "locked", error, google: a.google ?? false, email: a.email ?? false }
              : {
                  kind: "open",
                  required: a.required,
                  role: a.role,
                  google: a.google ?? false,
                  email: a.email ?? false,
                  reportEmails: a.report_emails ?? false,
                  identity: a.identity ?? null,
                },
          );
        },
        // Can't tell: show the app. If it is locked after all, its first API call re-locks it.
        () => live.current && setState(OPEN_APP),
      ),
    [],
  );

  useEffect(() => {
    live.current = true;
    if (arrival.cleanUrl) navigate(arrival.cleanUrl, { replace: true });
    if (arrival.code) {
      api.unlock(arrival.code).then(
        () => check(),
        (err: unknown) => check(err instanceof ApiError ? `That link didn't work: ${err.message}` : undefined),
      );
    } else {
      void check();
    }
    const relock = () => setState(lockedFrom);
    window.addEventListener(ACCESS_LOCKED_EVENT, relock);
    return () => {
      live.current = false;
      window.removeEventListener(ACCESS_LOCKED_EVENT, relock);
    };
  }, [arrival, check, navigate]);

  const logout = useCallback(async () => {
    await api.logout().catch(() => undefined);
    setState(lockedFrom);
    void check();
  }, [check]);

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
  if (LOGIN_PATH.test(location.pathname)) {
    if (state.kind === "open") return <Navigate to="/" replace />;
    return (
      <LoginScreen
        google={state.google ?? false}
        email={state.email ?? false}
        initialError={arrival.googleError}
        onSignedIn={() => void check()}
      />
    );
  }
  if (state.kind === "locked") {
    // A sample report's link works without a code (the API shows only the featured ones).
    if (!state.error && REPORT_PATH.test(location.pathname)) {
      return (
        <AccessContext.Provider value={PREVIEW}>
          <Outlet />
        </AccessContext.Provider>
      );
    }
    return <LockScreen initialError={state.error} onUnlock={() => check()} />;
  }
  if (state.required && state.role === "visitor" && (state.google || state.email) && !state.identity) {
    return (
      <WelcomeScreen
        google={state.google}
        email={state.email}
        initialError={arrival.googleError}
        next={`${location.pathname}${location.search}${location.hash}`}
        onGuest={() => setState({ ...state, identity: { kind: "guest", name: "Guest", email: "" } })}
        onSignedIn={() => void check()}
        onExpired={() => void check()}
      />
    );
  }
  return (
    <AccessContext.Provider value={access}>
      <Outlet />
    </AccessContext.Provider>
  );
}

/** The page around the lock and welcome screens: logo, theme toggle, a centred column. */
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

const finePointer = () => typeof window.matchMedia === "function" && window.matchMedia("(pointer: fine)").matches;

/** The landing page, with the access-code form in its hero. */
function LockScreen({ onUnlock, initialError }: { onUnlock: () => Promise<unknown>; initialError?: string }) {
  const [code, setCode] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(initialError ?? null);
  const input = useRef<HTMLInputElement>(null);
  // Focus the field straight away with a mouse; on a phone that would cover the page with a keyboard.
  const [autoFocus] = useState(finePointer);
  // The featured reports, readable without a code: linked from the page as samples.
  const [samples, setSamples] = useState<ReportSummary[]>([]);

  useEffect(() => {
    document.title = "Compete · AI competitor analysis";
    let live = true;
    api.listReports().then(
      (list) => live && setSamples(list.featured),
      () => undefined, // no samples to link to; the page works without them
    );
    return () => {
      live = false;
    };
  }, []);

  function enterCode() {
    window.scrollTo({ top: 0, behavior: "smooth" });
    input.current?.focus({ preventScroll: true });
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!code.trim() || submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      await api.unlock(code.trim());
      await onUnlock(); // stays on "Checking…" until the app (or the welcome screen) shows
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong.");
      setSubmitting(false);
    }
  }

  const form = (
    <form onSubmit={submit}>
      <label htmlFor="access-code" className="mb-2.5 flex items-center gap-2 text-sm font-semibold text-ink">
        <span aria-hidden className="grid size-6 place-items-center rounded-full bg-accent-soft text-accent-ink">
          <Lock width={13} height={13} />
        </span>
        Access code
      </label>
      {/* a slowly turning blue-to-orange ring around the field, with a soft glow */}
      <div className="landing-ring relative rounded-[1.1rem] p-0.5 shadow-[0_18px_50px_-18px_var(--accent)] transition focus-within:shadow-[0_18px_60px_-14px_var(--accent)]">
        <div className="flex items-center gap-2 rounded-2xl bg-surface p-1.5 pl-4 transition">
          <input
            ref={input}
            id="access-code"
            name="access-code"
            type="password"
            value={code}
            onChange={(e) => setCode(e.target.value)}
            placeholder="Enter your code"
            autoComplete="off"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            maxLength={200}
            autoFocus={autoFocus}
            aria-invalid={error ? true : undefined}
            aria-describedby={error ? "access-error" : "access-help"}
            className="min-w-0 flex-1 bg-transparent py-2.5 text-base text-ink outline-none placeholder:text-ink-2"
          />
          <button
            type="submit"
            disabled={!code.trim() || submitting}
            className="inline-flex shrink-0 items-center gap-2 rounded-xl bg-linear-to-br from-cta to-cta-deep px-5 py-3 text-sm font-semibold text-on-fill shadow-[0_6px_16px_-6px_var(--cta)] transition enabled:hover:brightness-110 disabled:cursor-not-allowed"
          >
            {submitting ? "Checking…" : "Unlock"}
            <ArrowRight />
          </button>
        </div>
      </div>
      {error ? (
        <p id="access-error" role="alert" className="mt-3 min-h-5 text-sm text-critical-ink">
          {error}
        </p>
      ) : (
        <p id="access-help" className="mt-3 min-h-5 text-sm text-ink-3">
          Invite-only. Got a sign-in link? Open it and you're straight in.{" "}
          <Link to="/pricing?plan=starter" className="font-medium text-ink-2 underline underline-offset-2 hover:text-ink">
            No code? Request an invite
          </Link>
          . Already have an account?{" "}
          <Link to="/login" className="font-medium text-ink-2 underline underline-offset-2 hover:text-ink">
            Log in
          </Link>
          .
        </p>
      )}
    </form>
  );

  return <LandingPage form={form} onEnterCode={enterCode} samples={samples} />;
}

/** After the code: sign in with Google or an email-and-password account, or carry on as a guest. */
function WelcomeScreen({
  google,
  email,
  next,
  initialError,
  onGuest,
  onSignedIn,
  onExpired,
}: {
  google: boolean;
  email: boolean;
  next: string;
  initialError: string | null;
  onGuest: () => void;
  onSignedIn: () => void;
  onExpired: () => void;
}) {
  const [busy, setBusy] = useState<"google" | "guest" | null>(null);
  const [error, setError] = useState<string | null>(initialError);

  useEffect(() => {
    document.title = "Compete · Welcome";
  }, []);

  async function guest() {
    setBusy("guest");
    setError(null);
    try {
      await api.continueAsGuest();
      onGuest();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return onExpired();
      setError("Something went wrong. Try again.");
      setBusy(null);
    }
  }

  const choice =
    "inline-flex w-full items-center justify-center gap-2.5 rounded-xl px-4 py-3 font-medium transition disabled:cursor-not-allowed disabled:opacity-50";
  const ways = google && email ? "Sign in with Google or an account" : google ? "Sign in with Google" : "Sign in or create an account";
  return (
    <GateShell>
      <GateIcon>
        <User width={20} height={20} />
      </GateIcon>
      <h1 className="mt-5 font-serif text-3xl font-semibold tracking-tight text-ink text-balance">Welcome in</h1>
      <p className="mt-2 text-ink-2 text-pretty">
        {ways} so your reports stay private to you, or continue as a guest. Guests share one account, so they see
        each other's reports.
      </p>

      <div className="mt-7 space-y-3">
        {google && (
          <a
            href={googleSignInUrl(next)}
            onClick={() => setBusy("google")}
            aria-disabled={busy !== null || undefined}
            className={`${choice} border border-line-strong/70 bg-surface text-ink shadow-[0_1px_2px_rgba(0,0,0,0.04)] hover:bg-surface-2 aria-disabled:pointer-events-none aria-disabled:opacity-50`}
          >
            <GoogleG />
            {busy === "google" ? "Opening Google…" : "Continue with Google"}
          </a>
        )}
        {google && email && <Or />}
        {email && <AccountForms disabled={busy !== null} onSignedIn={onSignedIn} onExpired={onExpired} />}
        <Or />
        <button
          type="button"
          onClick={() => void guest()}
          disabled={busy !== null}
          className={`${choice} bg-ink text-plane hover:opacity-90`}
        >
          {busy === "guest" ? "One moment…" : "Continue as guest"}
          <ArrowRight />
        </button>
      </div>

      <p role="alert" className="mt-3 min-h-5 text-sm text-critical-ink">
        {error}
      </p>
      <p className="mt-2 text-xs text-ink-3 text-pretty">
        {google ? "Google shares only your name and email address with this site. " : ""}
        {email ? "Your email address is used only for your account." : ""}
      </p>
    </GateShell>
  );
}

/** Logging in to an existing account, without the access code (signing up still needs one). */
function LoginScreen({
  google,
  email,
  initialError,
  onSignedIn,
}: {
  google: boolean;
  email: boolean;
  initialError: string | null;
  onSignedIn: () => void;
}) {
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    document.title = "Log in · Compete";
  }, []);

  return (
    <GateShell>
      <GateIcon>
        <User width={20} height={20} />
      </GateIcon>
      <h1 className="mt-5 font-serif text-3xl font-semibold tracking-tight text-ink text-balance">Log in</h1>
      <p className="mt-2 text-ink-2 text-pretty">
        Welcome back. Log in with the{" "}
        {google && email ? "Google account or email address" : google ? "Google account" : "email address"} you signed
        up with.
      </p>

      <div className="mt-7 space-y-3">
        {google && (
          <a
            href={googleSignInUrl("/")}
            onClick={() => setBusy(true)}
            aria-disabled={busy || undefined}
            className="inline-flex w-full items-center justify-center gap-2.5 rounded-xl border border-line-strong/70 bg-surface px-4 py-3 font-medium text-ink shadow-[0_1px_2px_rgba(0,0,0,0.04)] transition hover:bg-surface-2 aria-disabled:pointer-events-none aria-disabled:opacity-50"
          >
            <GoogleG />
            {busy ? "Opening Google…" : "Continue with Google"}
          </a>
        )}
        {google && email && <Or />}
        {email && <AccountForms signInOnly disabled={busy} onSignedIn={onSignedIn} onExpired={onSignedIn} />}
        {!google && !email && (
          <p className="text-sm text-ink-2">Logging in isn't available right now. Enter your access code to get in.</p>
        )}
      </div>

      <p role="alert" className="mt-3 min-h-5 text-sm text-critical-ink text-pretty">
        {initialError}
      </p>
      <p className="mt-4 text-sm text-ink-2">
        New to Compete?{" "}
        <Link to="/" className="font-medium text-accent-ink hover:underline">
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
