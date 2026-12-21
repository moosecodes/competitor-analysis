import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { api, ApiError, type CodeSent } from "../api/client";
import {
  codeProblem,
  emailProblem,
  MAX_NAME,
  MAX_PASSWORD,
  MIN_PASSWORD,
  nameProblem,
  newPasswordProblem,
  passwordProblem,
  passwordRules,
  retypeProblem,
  type PasswordRule,
} from "../lib/validation";
import { ArrowRight, Check } from "./icons";

/**
 * Email-and-password accounts, on the sign-up and log-in pages: sign in, create an account
 * (confirmed with an emailed code), or reset a forgotten password.
 *
 * Each field is checked in the browser (lib/validation.ts) and its problem shown beneath it,
 * once the field has been left with something in it or the form is sent; nothing is sent
 * until every field passes. The server checks again (backend/app/accounts.py) and has the
 * final say, e.g. on passwords known from data breaches.
 */

type Step =
  | { kind: "signin" }
  | { kind: "register" }
  | { kind: "confirm"; token: string; email: string }
  | { kind: "forgot" }
  | { kind: "reset"; email: string };

/** A form's fields, by input name, with what's wrong with each (null when it's fine). */
type Problems = Record<string, string | null>;

const field =
  "w-full min-w-0 rounded-xl border border-line-strong/70 bg-surface px-3.5 py-2.5 text-base text-ink outline-none placeholder:text-ink-3 focus:border-accent focus:ring-2 focus:ring-accent/30 aria-invalid:border-critical aria-invalid:focus:ring-critical/30";
const primary =
  "inline-flex w-full items-center justify-center gap-2 rounded-xl bg-linear-to-br from-cta to-cta-deep glow px-4 py-3 font-semibold text-on-fill transition enabled:hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-60";
const link = "text-sm text-ink-2 underline-offset-2 hover:text-ink hover:underline";

export function AccountForms({
  disabled,
  signUp = false,
  onSignedIn,
}: {
  disabled: boolean;
  /** The sign-up page: starts on "Create account", with "Sign in" beside it. Without it (the
   * log-in page), only signing in. */
  signUp?: boolean;
  onSignedIn: () => void;
}) {
  const [step, setStep] = useState<Step>({ kind: signUp ? "register" : "signin" });
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [retyped, setRetyped] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // Fields whose problem is on show: left with something typed, or after trying to send.
  const [checked, setChecked] = useState<ReadonlySet<string>>(new Set());
  const [secondsLeft, waitFor] = useCountdown();

  function go(next: Step) {
    setStep(next);
    setError(null);
    setNotice(null);
    setCode("");
    setRetyped("");
    setChecked(new Set());
    if (next.kind !== "signin" && next.kind !== "register") setPassword("");
  }

  function codeSent(sent: CodeSent) {
    waitFor(sent.resend_after_seconds);
  }

  /** A field was left: show its problem, unless it's still empty (just tabbing past). */
  const leave = (fieldName: string, value: string) => () => {
    if (value) setChecked((c) => (c.has(fieldName) ? c : new Set(c).add(fieldName)));
  };
  /** The problem to show beneath a field, if any. */
  const shown = (problems: Problems, fieldName: string) => (checked.has(fieldName) ? (problems[fieldName] ?? null) : null);

  /** Runs a request, showing what went wrong. */
  async function attempt(run: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await run();
    } catch (err) {
      if (err instanceof ApiError && err.status === 429 && err.retryAfterSeconds && err.retryAfterSeconds <= 120) {
        waitFor(err.retryAfterSeconds);
      }
      setError(err instanceof ApiError ? err.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  }

  /** Sends the form if every field passes; otherwise shows each problem and moves to the first. */
  const submit = (event: FormEvent<HTMLFormElement>, problems: Problems, run: () => Promise<void>) => {
    event.preventDefault();
    if (busy) return;
    const failing = Object.keys(problems).filter((k) => problems[k]);
    if (failing.length) {
      setChecked((c) => new Set([...c, ...Object.keys(problems)]));
      setError(null);
      event.currentTarget.querySelector<HTMLInputElement>(`[name="${failing[0]}"]`)?.focus();
      return;
    }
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
    const passwordName = registering ? "new-password" : "password";
    const problems: Problems = {
      ...(registering ? { name: nameProblem(name) } : {}),
      email: emailProblem(email),
      [passwordName]: registering ? newPasswordProblem(password, email) : passwordProblem(password),
      ...(registering ? { "retype-password": retypeProblem(password, retyped) } : {}),
    };
    return (
      <div className="rounded-2xl border border-line bg-surface-2/40 p-4 text-left">
        {signUp && (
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
          noValidate
          onSubmit={(e) =>
            submit(e, problems, async () => {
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
            <Field label="Name" error={shown(problems, "name")}>
              {(props) => (
                <input
                  {...props}
                  name="name"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  onBlur={leave("name", name)}
                  autoComplete="name"
                  maxLength={MAX_NAME}
                  required
                  className={field}
                />
              )}
            </Field>
          )}
          <EmailField
            value={email}
            onChange={setEmail}
            onBlur={leave("email", email)}
            autoComplete={registering ? "email" : "username"}
            error={shown(problems, "email")}
          />
          <PasswordField
            label="Password"
            value={password}
            onChange={setPassword}
            onBlur={leave(passwordName, password)}
            autoComplete={registering ? "new-password" : "current-password"}
            error={shown(problems, passwordName)}
            rules={registering ? newPasswordRules(password, retyped, email) : undefined}
            extra={
              registering ? undefined : (
                <button type="button" onClick={() => go({ kind: "forgot" })} className={link}>
                  Forgot password?
                </button>
              )
            }
          />
          {registering && (
            <PasswordField
              label="Retype password"
              name="retype-password"
              value={retyped}
              onChange={setRetyped}
              onBlur={leave("retype-password", retyped)}
              autoComplete="new-password"
              error={shown(problems, "retype-password")}
            />
          )}
          {errorLine}
          <button type="submit" disabled={disabled || busy} className={primary}>
            {busy ? (registering ? "Creating…" : "Signing in…") : registering ? "Create account" : "Sign in"}
            <ArrowRight />
          </button>
        </form>
      </div>
    );
  }

  if (step.kind === "confirm") {
    const problems: Problems = { "one-time-code": codeProblem(code) };
    return (
      <Panel title="Confirm Your Email">
        <form
          noValidate
          onSubmit={(e) =>
            submit(e, problems, async () => {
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
          <CodeField
            value={code}
            onChange={setCode}
            onBlur={leave("one-time-code", code)}
            error={shown(problems, "one-time-code")}
          />
          {errorLine}
          {noticeLine}
          <button type="submit" disabled={disabled || busy} className={primary}>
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
                  setChecked(new Set());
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
    const problems: Problems = { email: emailProblem(email) };
    return (
      <Panel title="Reset Your Password">
        <form
          noValidate
          onSubmit={(e) =>
            submit(e, problems, async () => {
              codeSent(await api.startReset(email.trim()));
              go({ kind: "reset", email: email.trim().toLowerCase() });
            })
          }
          className="space-y-3"
        >
          <p className="text-sm text-ink-2 text-pretty">
            Enter your account's email address and we'll send you a code to set a new password.
          </p>
          <EmailField
            value={email}
            onChange={setEmail}
            onBlur={leave("email", email)}
            autoComplete="username"
            error={shown(problems, "email")}
          />
          {errorLine}
          <button type="submit" disabled={disabled || busy} className={primary}>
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

  const problems: Problems = {
    "one-time-code": codeProblem(code),
    "new-password": newPasswordProblem(password, step.email),
    "retype-password": retypeProblem(password, retyped),
  };
  return (
    <Panel title="Set a New Password">
      <form
        noValidate
        onSubmit={(e) =>
          submit(e, problems, async () => {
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
        <CodeField
          value={code}
          onChange={setCode}
          onBlur={leave("one-time-code", code)}
          error={shown(problems, "one-time-code")}
        />
        <PasswordField
          label="New password"
          value={password}
          onChange={setPassword}
          onBlur={leave("new-password", password)}
          autoComplete="new-password"
          error={shown(problems, "new-password")}
          rules={newPasswordRules(password, retyped, step.email)}
        />
        <PasswordField
          label="Retype new password"
          name="retype-password"
          value={retyped}
          onChange={setRetyped}
          onBlur={leave("retype-password", retyped)}
          autoComplete="new-password"
          error={shown(problems, "retype-password")}
        />
        {errorLine}
        {noticeLine}
        <button type="submit" disabled={disabled || busy} className={primary}>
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
                setChecked(new Set());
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

/** What a field's input needs to be labelled, marked invalid and described by its messages. */
interface InputProps {
  id: string;
  "aria-invalid": true | undefined;
  "aria-describedby": string | undefined;
}

/** A labelled field, with an optional hint and the problem with its value (if it has one). */
function Field({
  label,
  hint,
  error,
  extra,
  children,
}: {
  label: string;
  hint?: ReactNode;
  error?: string | null;
  extra?: ReactNode;
  children: (props: InputProps) => ReactNode;
}) {
  const id = useId();
  const hintId = `${id}-hint`;
  const errorId = `${id}-error`;
  const describedBy = [error && errorId, hint && hintId].filter(Boolean).join(" ") || undefined;
  return (
    <div>
      <div className="mb-1 flex items-baseline justify-between gap-2">
        <label htmlFor={id} className="text-sm font-medium text-ink">
          {label}
        </label>
        {extra}
      </div>
      {children({ id, "aria-invalid": error ? true : undefined, "aria-describedby": describedBy })}
      {error && (
        <p id={errorId} className="mt-1 text-sm text-critical-ink text-pretty">
          {error}
        </p>
      )}
      {hint && (
        <div id={hintId} className="mt-1 text-xs text-ink-3">
          {hint}
        </div>
      )}
    </div>
  );
}

function EmailField({
  value,
  onChange,
  onBlur,
  autoComplete,
  error,
}: {
  value: string;
  onChange: (value: string) => void;
  onBlur: () => void;
  autoComplete: "email" | "username";
  error: string | null;
}) {
  return (
    <Field label="Email" error={error}>
      {(props) => (
        <input
          {...props}
          name="email"
          type="email"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onBlur={onBlur}
          autoComplete={autoComplete}
          autoCapitalize="none"
          spellCheck={false}
          maxLength={254}
          required
          className={field}
        />
      )}
    </Field>
  );
}

/** A new password's rules, plus whether the retyped copy matches, for the checklist. */
function newPasswordRules(password: string, retyped: string, email: string): PasswordRule[] {
  return [...passwordRules(password, email), { label: "Both passwords match", met: !!retyped && retyped === password }];
}

function PasswordField({
  label,
  name,
  value,
  onChange,
  onBlur,
  autoComplete,
  error,
  rules,
  extra,
}: {
  label: string;
  /** Defaults to "new-password" or "password", from autoComplete. */
  name?: string;
  value: string;
  onChange: (value: string) => void;
  onBlur: () => void;
  autoComplete: "current-password" | "new-password";
  error: string | null;
  /** A new password's rules, shown beneath it as a checklist that updates while it's typed. */
  rules?: PasswordRule[];
  extra?: ReactNode;
}) {
  const [shown, setShown] = useState(false);
  return (
    <Field label={label} hint={rules && <Checklist rules={rules} />} error={error} extra={extra}>
      {(props) => (
        <div className="relative">
          <input
            {...props}
            name={name ?? (autoComplete === "new-password" ? "new-password" : "password")}
            type={shown ? "text" : "password"}
            value={value}
            onChange={(e) => onChange(e.target.value)}
            onBlur={onBlur}
            autoComplete={autoComplete}
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            maxLength={MAX_PASSWORD}
            minLength={autoComplete === "new-password" ? MIN_PASSWORD : undefined}
            required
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
      )}
    </Field>
  );
}

/** Each rule with a tick once it's met (an open circle until then), updating as the password is typed. */
function Checklist({ rules }: { rules: PasswordRule[] }) {
  return (
    <ul aria-label="Password requirements" className="mt-2 grid gap-1">
      {rules.map((rule) => (
        <li
          key={rule.label}
          className={`flex items-center gap-1.5 transition-colors ${rule.met ? "text-good-ink" : "text-ink-3"}`}
        >
          <span aria-hidden className="grid size-3.5 shrink-0 place-items-center">
            {rule.met ? (
              <Check width={14} height={14} strokeWidth={2.2} />
            ) : (
              <span className="size-2 rounded-full border border-current" />
            )}
          </span>
          {rule.label}
          <span className="sr-only">{rule.met ? " (done)" : " (not yet)"}</span>
        </li>
      ))}
    </ul>
  );
}

function CodeField({
  value,
  onChange,
  onBlur,
  error,
}: {
  value: string;
  onChange: (value: string) => void;
  onBlur: () => void;
  error: string | null;
}) {
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    input.current?.focus();
  }, []);
  return (
    <Field label="Code" error={error}>
      {(props) => (
        <input
          {...props}
          ref={input}
          name="one-time-code"
          value={value}
          onChange={(e) => onChange(e.target.value.replace(/[^\d ]/g, "").slice(0, 7))}
          onBlur={onBlur}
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
