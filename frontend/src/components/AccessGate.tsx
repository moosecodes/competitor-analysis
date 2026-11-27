import { useEffect, useState, type FormEvent } from "react";
import { Outlet } from "react-router";
import { ACCESS_LOCKED_EVENT, api, ApiError } from "../api/client";
import { ArrowRight, Lock } from "./icons";
import { Logo } from "./Layout";
import { ThemeToggle } from "./ThemeToggle";

type State = "checking" | "locked" | "open";

/**
 * Keeps the app behind the access code. The server enforces it (every /api route answers
 * 401 without the cookie); this only decides whether to show the app or the lock screen.
 */
export function AccessGate() {
  const [state, setState] = useState<State>("checking");

  useEffect(() => {
    let live = true;
    api.getAccess().then(
      (access) => live && setState(access.required && !access.granted ? "locked" : "open"),
      // Can't tell: show the app. If it is locked after all, its first API call re-locks it.
      () => live && setState("open"),
    );
    const relock = () => setState("locked");
    window.addEventListener(ACCESS_LOCKED_EVENT, relock);
    return () => {
      live = false;
      window.removeEventListener(ACCESS_LOCKED_EVENT, relock);
    };
  }, []);

  if (state === "checking") return null;
  if (state === "locked") return <LockScreen onUnlock={() => setState("open")} />;
  return <Outlet />;
}

function LockScreen({ onUnlock }: { onUnlock: () => void }) {
  const [code, setCode] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    document.title = "Compete · Access code";
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!code.trim() || submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      await api.unlock(code.trim());
      onUnlock();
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
