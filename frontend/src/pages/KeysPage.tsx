import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { api, ApiError } from "../api/client";
import type { ApiKey, NewApiKey } from "../api/types";
import { KeyTable, NewSecret } from "../components/ApiKeys";
import { ArrowRight, Lock } from "../components/icons";
import { useAccess } from "../hooks/useAccess";

const MAX_KEYS = 5; // matches MAX_KEYS_PER_ACCOUNT in backend/app/apikeys.py

/** Your API keys: make one, copy it once, see how it's used, revoke it. Keys need an
 * account of your own, so guests are asked to sign in with Google or email. */
export function KeysPage() {
  const { identity, role, logout } = useAccess();
  const canHaveKeys = role === "admin" || identity?.kind === "google" || identity?.kind === "email";
  useEffect(() => {
    document.title = "API keys · Compete";
  }, []);

  return (
    <div className="mx-auto max-w-4xl px-4 pb-20 pt-10 sm:px-6 sm:pt-14">
      <p className="eyebrow">Developers</p>
      <h1 className="mt-2 font-serif text-3xl font-semibold tracking-tight text-ink sm:text-4xl">API keys</h1>
      <p className="mt-2 max-w-2xl text-ink-2 text-pretty">
        Fetch your reports and start new ones from your own code. A key sees exactly what your account sees.{" "}
        <Link to="/docs" className="font-medium text-accent-ink hover:underline">
          Read the API docs
        </Link>
        .
      </p>
      {canHaveKeys ? (
        <Keys />
      ) : (
        <div className="card mt-8 flex flex-col gap-4 p-6 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex gap-3">
            <Lock className="mt-0.5 shrink-0 text-ink-2" />
            <p className="text-ink-2">
              <span className="font-medium text-ink">API keys need an account of your own.</span> Guests share one
              account, so sign out and sign back in with Google or your email address to make a key.
            </p>
          </div>
          <button
            type="button"
            onClick={() => void logout()}
            className="inline-flex shrink-0 items-center gap-2 rounded-xl bg-ink px-4 py-2.5 text-sm font-medium text-plane hover:opacity-90"
          >
            Sign out <ArrowRight />
          </button>
        </div>
      )}
    </div>
  );
}

function Keys() {
  const [keys, setKeys] = useState<{ list: ApiKey[]; now: Date } | null>(null);
  const [created, setCreated] = useState<NewApiKey | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    () =>
      api.listMyKeys().then(
        (list) => setKeys({ list, now: new Date() }),
        (err: unknown) => setError(err instanceof Error ? err.message : "Couldn't load your keys."),
      ),
    [],
  );
  useEffect(() => {
    void load();
  }, [load]);

  async function create(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setError(null);
    try {
      setCreated(await api.createMyKey(name.trim()));
      setName("");
      await load();
    } catch (err) {
      setError(err instanceof ApiError || err instanceof Error ? err.message : "Couldn't make the key.");
    } finally {
      setBusy(false);
    }
  }

  async function revoke(key: ApiKey) {
    if (!window.confirm(`Revoke “${key.name}”? Anything using it stops working straight away.`)) return;
    try {
      await api.revokeMyKey(key.id);
      if (created?.id === key.id) setCreated(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't revoke the key.");
    }
  }

  const full = (keys?.list.length ?? 0) >= MAX_KEYS;
  return (
    <section aria-labelledby="new-key" className="mt-8">
      <form onSubmit={create} className="card p-5 sm:p-6">
        <h2 id="new-key" className="font-semibold text-ink">
          New key
        </h2>
        <div className="mt-3 flex flex-col gap-2 sm:flex-row">
          <label htmlFor="key-name" className="sr-only">
            Key name
          </label>
          <input
            id="key-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            maxLength={60}
            placeholder="What it's for, e.g. Sales dashboard"
            disabled={full}
            className="min-w-0 flex-1 rounded-xl border border-line-strong/70 bg-surface px-3.5 py-2.5 text-ink outline-none placeholder:text-ink-3 focus:border-accent focus:ring-2 focus:ring-accent/30 disabled:opacity-60"
          />
          <button
            type="submit"
            disabled={busy || full || !name.trim()}
            className="rounded-xl bg-linear-to-br from-cta to-cta-deep px-5 py-2.5 text-sm font-semibold text-on-fill transition enabled:hover:brightness-110 disabled:opacity-60"
          >
            {busy ? "Making…" : "Make key"}
          </button>
        </div>
        <p className="mt-2 text-xs text-ink-3">
          {full ? `You have ${MAX_KEYS} keys, the most allowed. Revoke one to make another.` : `Up to ${MAX_KEYS} keys.`}
        </p>
        {created && <NewSecret apiKey={created} onDone={() => setCreated(null)} />}
      </form>

      {error && (
        <p role="alert" className="mt-4 text-sm text-critical-ink">
          {error}
        </p>
      )}

      <h2 className="mt-10 font-semibold text-ink">
        Your keys <span className="tabular font-normal text-ink-2">{keys?.list.length ?? ""}</span>
      </h2>
      {keys === null ? (
        <p className="mt-3 text-sm text-ink-2">Loading…</p>
      ) : keys.list.length === 0 ? (
        <p className="mt-3 text-sm text-ink-2">No keys yet.</p>
      ) : (
        <KeyTable keys={keys.list} now={keys.now} onRevoke={(k) => void revoke(k)} />
      )}
    </section>
  );
}
