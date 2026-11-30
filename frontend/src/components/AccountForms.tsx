import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { api, ApiError, type CodeSent } from "../api/client";
import { ArrowRight } from "./icons";

/**
 * Email-and-password accounts, on the welcome screen after the access code: sign in,
 * create an account (confirmed with an emailed code), or reset a forgotten password.
 * The server does the checking (backend/app/accounts.py); this only collects the fields
 * with the autocomplete hints password managers need.
 */

type Step =
  | { kind: "signin" }
  | { kind: "register" }
  | { kind: "confirm"; token: string; email: string }
  | { kind: "forgot" }
  | { kind: "reset"; email: string };

const MIN_PASSWORD = 10; // matches MIN_LENGTH in backend/app/passwords.py
const CODE_LENGTH = 6;

const field =
  "w-full min-w-0 rounded-xl border border-line-strong/70 bg-surface px-3.5 py-2.5 text-base text-ink outline-none placeholder:text-ink-3 focus:border-accent focus:ring-2 focus:ring-accent/30";
const primary =
  "inline-flex w-full items-center justify-center gap-2 rounded-xl bg-linear-to-br from-cta to-cta-deep px-4 py-3 font-semibold text-on-fill transition enabled:hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-60";
const link = "text-sm text-ink-2 underline-offset-2 hover:text-ink hover:underline";

const digits = (value: string) => value.replace(/\D/g, "");

export function AccountForms({
  disabled,
  signInOnly = false,
  onSignedIn,
  onExpired,
}: {
  disabled: boolean;
  /** The log-in page: no "Create account" (signing up needs the access code first). */
  signInOnly?: boolean;
  onSignedIn: () => void;
  onExpired: () => void;
}) {
  const [step, setStep] = useState<Step>({ kind: "signin" });
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [secondsLeft, waitFor] = useCountdown();

  function go(next: Step) {
    setStep(next);
    setError(null);
    setNotice(null);
    setCode("");
    if (next.kind !== "signin" && next.kind !== "register") setPassword("");
  }

  function codeSent(sent: CodeSent) {
    waitFor(sent.resend_after_seconds);
  }

  /** Runs a request; a 401 means the access-code session ended, so the gate re-checks. */
  async function attempt(run: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await run();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return onExpired();
      if (err instanceof ApiError && err.status === 429 && err.retryAfterSeconds && err.retryAfterSeconds <= 120) {
        waitFor(err.retryAfterSeconds);
      }
      setError(err instanceof ApiError ? err.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  }

  const submit = (event: FormEvent, run: () => Promise<void>) => {
    event.preventDefault();
    void attempt(run);
  };

  const errorLine = error && (
    <p role="alert" className="text-sm text-critical-ink text-pretty">
      {error}
    </p>
  );
  const noticeLine = notice && (
    <p role="status" className="text-sm text-ink-2 text-pretty">
      {notice}
    </p>
  );

  if (step.kind === "signin" || step.kind === "register") {
    const registering = step.kind === "register";
    return (
      <div className="rounded-2xl border border-line bg-surface-2/40 p-4 text-left">
        {!signInOnly && (
          <div className="mb-4 grid grid-cols-2 gap-1 rounded-xl bg-surface-2 p-1 text-sm" role="group" aria-label="Account">
          {(["signin", "register"] as const).map((kind) => (
            <button
              key={kind}
              type="button"
              aria-pressed={step.kind === kind}
              onClick={() => go({ kind })}
              className={`rounded-lg px-3 py-1.5 font-medium transition ${
                step.kind === kind ? "bg-surface text-ink shadow-sm" : "text-ink-2 hover:text-ink"
              }`}
            >
              {kind === "signin" ? "Sign in" : "Create account"}
            </button>
          ))}
          </div>
        )}
        <form
          onSubmit={(e) =>
            submit(e, async () => {
              if (registering) {
                const started = await api.register(name.trim(), email.trim(), password);
                codeSent(started);
                go({ kind: "confirm", token: started.token, email: email.trim().toLowerCase() });
              } else {
                await api.signIn(email.trim(), password);
                onSignedIn();
              }
            })
          }
          className="space-y-3"
        >
          {registering && (
            <Field label="Name">
              {(id) => (
                <input
                  id={id}
                  name="name"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  autoComplete="name"
                  maxLength={80}
                  required
                  className={field}
                />
              )}
            </Field>
          )}
          <Field label="Email">
            {(id) => (
              <input
                id={id}
                name="email"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                autoComplete={registering ? "email" : "username"}
                maxLength={254}
                required
                className={field}
              />
            )}
          </Field>
          <PasswordField
            label="Password"
            value={password}
            onChange={setPassword}
            autoComplete={registering ? "new-password" : "current-password"}
            hint={registering ? `At least ${MIN_PASSWORD} characters. A few unrelated words work well.` : undefined}
            extra={
              registering ? undefined : (
                <button type="button" onClick={() => go({ kind: "forgot" })} className={link}>
                  Forgot password?
                </button>
              )
            }
          />
          {errorLine}
          <button
            type="submit"
            disabled={
              disabled || busy || !email.trim() || !password || (registering && (!name.trim() || password.length < MIN_PASSWORD))
            }
            className={primary}
          >
            {busy ? (registering ? "Creating…" : "Signing in…") : registering ? "Create account" : "Sign in"}
            <ArrowRight />
          </button>
        </form>
      </div>
    );
  }

  if (step.kind === "confirm") {
    return (
      <Panel title="Confirm your email">
        <form
          onSubmit={(e) =>
            submit(e, async () => {
              await api.confirmAccount(step.token, code);
              onSignedIn();
            })
          }
          className="space-y-3"
        >
          <p className="text-sm text-ink-2 text-pretty">
            We sent a 6-digit code to <span className="break-all font-medium text-ink">{step.email}</span>. Enter it to
            finish making your account. It works for 15 minutes.
          </p>
          <CodeField value={code} onChange={setCode} />
          {errorLine}
          {noticeLine}
          <button type="submit" disabled={disabled || busy || digits(code).length !== CODE_LENGTH} className={primary}>
            {busy ? "Checking…" : "Confirm and sign in"}
            <ArrowRight />
          </button>
          <div className="flex flex-wrap justify-between gap-2 pt-1">
            <button type="button" onClick={() => go({ kind: "register" })} className={link}>
              Start over
            </button>
            <ResendButton
              secondsLeft={secondsLeft}
              disabled={busy}
              onClick={() =>
                void attempt(async () => {
                  codeSent(await api.resendConfirmation(step.token));
                  setCode("");
                  setNotice("A new code is on its way. The old one no longer works.");
                })
              }
            />
          </div>
        </form>
      </Panel>
    );
  }

  if (step.kind === "forgot") {
    return (
      <Panel title="Reset your password">
        <form
          onSubmit={(e) =>
            submit(e, async () => {
              codeSent(await api.startReset(email.trim()));
              go({ kind: "reset", email: email.trim().toLowerCase() });
            })
          }
          className="space-y-3"
        >
          <p className="text-sm text-ink-2 text-pretty">
            Enter your account's email address and we'll send you a code to set a new password.
          </p>
          <Field label="Email">
            {(id) => (
              <input
                id={id}
                name="email"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                autoComplete="username"
                maxLength={254}
                required
                className={field}
              />
            )}
          </Field>
          {errorLine}
          <button type="submit" disabled={disabled || busy || !email.trim()} className={primary}>
            {busy ? "Sending…" : "Email me a reset code"}
            <ArrowRight />
          </button>
          <button type="button" onClick={() => go({ kind: "signin" })} className={link}>
            Back to sign in
          </button>
        </form>
      </Panel>
    );
  }

  return (
    <Panel title="Set a new password">
      <form
        onSubmit={(e) =>
          submit(e, async () => {
            await api.finishReset(step.email, code, password);
            onSignedIn();
          })
        }
        className="space-y-3"
      >
        <p className="text-sm text-ink-2 text-pretty">
          If <span className="break-all font-medium text-ink">{step.email}</span> has an account, we've sent it a
          6-digit code. It works for 15 minutes.
        </p>
        {/* For password managers: which account the new password is for. */}
        <input type="email" name="email" value={step.email} autoComplete="username" readOnly hidden />
        <CodeField value={code} onChange={setCode} />
        <PasswordField
          label="New password"
          value={password}
          onChange={setPassword}
          autoComplete="new-password"
          hint={`At least ${MIN_PASSWORD} characters. Signing in elsewhere will need it too.`}
        />
        {errorLine}
        {noticeLine}
        <button
          type="submit"
          disabled={disabled || busy || digits(code).length !== CODE_LENGTH || password.length < MIN_PASSWORD}
          className={primary}
        >
          {busy ? "Saving…" : "Set password and sign in"}
          <ArrowRight />
        </button>
        <div className="flex flex-wrap justify-between gap-2 pt-1">
          <button type="button" onClick={() => go({ kind: "signin" })} className={link}>
            Back to sign in
          </button>
          <ResendButton
            secondsLeft={secondsLeft}
            disabled={busy}
            onClick={() =>
              void attempt(async () => {
                codeSent(await api.startReset(step.email));
                setCode("");
                setNotice("If the address has an account, a new code is on its way.");
              })
            }
          />
        </div>
      </form>
    </Panel>
  );
}

/** A countdown in whole seconds: [seconds left, start(seconds)]. */
function useCountdown(): [number, (seconds: number) => void] {
  const [clock, setClock] = useState({ at: 0, now: 0 });
  const running = clock.at > clock.now;
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => setClock((c) => ({ ...c, now: Date.now() })), 1000);
    return () => window.clearInterval(timer);
  }, [running]);
  const start = (seconds: number) => {
    const now = Date.now();
    setClock({ at: now + seconds * 1000, now });
  };
  return [running ? Math.ceil((clock.at - clock.now) / 1000) : 0, start];
}

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="rounded-2xl border border-line bg-surface-2/40 p-4 text-left">
      <h2 className="mb-2 font-semibold text-ink">{title}</h2>
      {children}
    </section>
  );
}

function Field({ label, children, extra }: { label: string; children: (id: string) => ReactNode; extra?: ReactNode }) {
  const id = useId();
  return (
    <div>
      <div className="mb-1 flex items-baseline justify-between gap-2">
        <label htmlFor={id} className="text-sm font-medium text-ink">
          {label}
        </label>
        {extra}
      </div>
      {children(id)}
    </div>
  );
}

function PasswordField({
  label,
  value,
  onChange,
  autoComplete,
  hint,
  extra,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  autoComplete: "current-password" | "new-password";
  hint?: string;
  extra?: ReactNode;
}) {
  const [shown, setShown] = useState(false);
  const hintId = useId();
  return (
    <Field label={label} extra={extra}>
      {(id) => (
        <>
          <div className="relative">
            <input
              id={id}
              name={autoComplete === "new-password" ? "new-password" : "password"}
              type={shown ? "text" : "password"}
              value={value}
              onChange={(e) => onChange(e.target.value)}
              autoComplete={autoComplete}
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              maxLength={128}
              required
              aria-describedby={hint ? hintId : undefined}
              className={`${field} pr-16`}
            />
            <button
              type="button"
              onClick={() => setShown((s) => !s)}
              aria-pressed={shown}
              aria-label={shown ? "Hide password" : "Show password"}
              className="absolute inset-y-1 right-1 rounded-lg px-2.5 text-xs font-medium text-ink-2 hover:bg-surface-2 hover:text-ink"
            >
              {shown ? "Hide" : "Show"}
            </button>
          </div>
          {hint && (
            <p id={hintId} className="mt-1 text-xs text-ink-3">
              {hint}
            </p>
          )}
        </>
      )}
    </Field>
  );
}

function CodeField({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => input.current?.focus(), []);
  return (
    <Field label="Code">
      {(id) => (
        <input
          ref={input}
          id={id}
          name="one-time-code"
          value={value}
          onChange={(e) => onChange(e.target.value.replace(/[^\d ]/g, "").slice(0, 7))}
          placeholder="123456"
          inputMode="numeric"
          autoComplete="one-time-code"
          required
          className={`${field} tabular text-center font-mono text-xl tracking-[0.4em]`}
        />
      )}
    </Field>
  );
}

function ResendButton({ secondsLeft, disabled, onClick }: { secondsLeft: number; disabled: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled || secondsLeft > 0}
      className="text-sm text-ink-2 underline-offset-2 enabled:hover:text-ink enabled:hover:underline disabled:text-ink-3"
    >
      {secondsLeft > 0 ? `Send a new code in ${secondsLeft}s` : "Send a new code"}
    </button>
  );
}
