import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { Outlet, useLocation, useNavigate } from "react-router";
import { ACCESS_LOCKED_EVENT, api, ApiError } from "../api/client";
import type { Role } from "../api/types";
import { AccessContext, type AccessInfo } from "../hooks/useAccess";
import { ArrowRight, Lock } from "./icons";
import { Logo } from "./Layout";
import { ThemeToggle } from "./ThemeToggle";

type State =
  | { kind: "checking" }
  | { kind: "locked"; error?: string }
  | { kind: "open"; required: boolean; role: Role | null };

/**
 * Keeps the app behind an access code. The server enforces it (every /api route answers
 * 401 without a session); this only decides whether to show the app or the lock screen.
 *
 * A sign-in link (/?code=…, from the admin panel) unlocks straight away; the code is then
 * dropped from the address bar.
 */
export function AccessGate() {
  const location = useLocation();
  const navigate = useNavigate();
  const [state, setState] = useState<State>({ kind: "checking" });
  // Read once, on first render: the link's code and the address to show without it.
  const [link] = useState(() => {
    const params = new URLSearchParams(location.search);
    const code = params.get("code");
    params.delete("code");
    const rest = params.toString();
    return code ? { code, cleanUrl: `${location.pathname}${rest ? `?${rest}` : ""}${location.hash}` } : null;
  });

  useEffect(() => {
    let live = true;
    const check = (error?: string) =>
      api.getAccess().then(
        (a) => live && setState(a.required && !a.granted ? { kind: "locked", error } : { kind: "open", ...a }),
        // Can't tell: show the app. If it is locked after all, its first API call re-locks it.
        () => live && setState({ kind: "open", required: false, role: null }),
      );
    if (link) {
      navigate(link.cleanUrl, { replace: true });
      api.unlock(link.code).then(
        () => check(),
        (err: unknown) => check(err instanceof ApiError ? `That link didn't work: ${err.message}` : undefined),
      );
    } else {
      check();
    }
    const relock = () => setState({ kind: "locked" });
    window.addEventListener(ACCESS_LOCKED_EVENT, relock);
    return () => {
      live = false;
      window.removeEventListener(ACCESS_LOCKED_EVENT, relock);
    };
  }, [link, navigate]);

  const logout = useCallback(async () => {
    await api.logout().catch(() => undefined);
    setState({ kind: "locked" });
  }, []);

  const access = useMemo<AccessInfo>(
    () => ({
      required: state.kind === "open" && state.required,
      role: state.kind === "open" ? state.role : null,
      logout,
    }),
    [state, logout],
  );

  if (state.kind === "checking") return null;
  if (state.kind === "locked") {
    return (
      <LockScreen
        initialError={state.error}
        onUnlock={(role) => setState({ kind: "open", required: true, role })}
      />
    );
  }
  return (
    <AccessContext.Provider value={access}>
      <Outlet />
    </AccessContext.Provider>
  );
}

function LockScreen({ onUnlock, initialError }: { onUnlock: (role: Role | null) => void; initialError?: string }) {
  const [code, setCode] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(initialError ?? null);

  useEffect(() => {
    document.title = "Compete · Access code";
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!code.trim() || submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      const result = await api.unlock(code.trim());
      onUnlock(result?.role ?? null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong.");
      setSubmitting(false);
    }
  }

  return (
    <div className="flex min-h-dvh flex-col">
      <header className="mx-auto flex h-14 w-full max-w-6xl items-center justify-between px-4 sm:px-6">
        <Logo />
        <ThemeToggle />
      </header>
      <main id="main" className="flex flex-1 items-center justify-center px-4 pb-24 pt-10">
        <div className="w-full max-w-sm text-center">
          <span className="mx-auto grid size-12 place-items-center rounded-2xl border border-line bg-surface text-ink-2">
            <Lock width={20} height={20} />
          </span>
          <h1 className="mt-5 font-serif text-3xl font-semibold tracking-tight text-ink text-balance">
            This demo is private
          </h1>
          <p className="mt-2 text-ink-2 text-pretty">Enter the access code to continue.</p>

          <form onSubmit={submit} className="mt-7 text-left">
            <label htmlFor="access-code" className="sr-only">
              Access code
            </label>
            <div className="flex items-center gap-2 rounded-2xl border border-line-strong/70 bg-surface p-1.5 pl-4 shadow-[0_1px_2px_rgba(0,0,0,0.04),0_8px_24px_-12px_rgba(0,0,0,0.12)] transition focus-within:border-accent focus-within:ring-4 focus-within:ring-accent/15">
              <input
                id="access-code"
                name="access-code"
                type="password"
                value={code}
                onChange={(e) => setCode(e.target.value)}
                placeholder="Access code"
                autoComplete="off"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                maxLength={200}
                autoFocus
                aria-invalid={error ? true : undefined}
                aria-describedby={error ? "access-error" : undefined}
                className="min-w-0 flex-1 bg-transparent py-2 text-base text-ink outline-none placeholder:text-ink-3"
              />
              <button
                type="submit"
                disabled={!code.trim() || submitting}
                className="inline-flex shrink-0 items-center gap-2 rounded-xl bg-ink px-4 py-2.5 text-sm font-medium text-plane transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
              >
                {submitting ? "Checking…" : "Unlock"}
                <ArrowRight />
              </button>
            </div>
            <p id="access-error" role="alert" className="mt-3 min-h-5 text-sm text-critical-ink">
              {error}
            </p>
          </form>
        </div>
      </main>
    </div>
  );
}
