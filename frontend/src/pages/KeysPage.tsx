import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { api, ApiError } from "../api/client";
import type { ApiKey, NewApiKey } from "../api/types";
import { KeyTable, NewSecret } from "../components/ApiKeys";
import { Lock } from "../components/icons";
import { useAccess } from "../hooks/useAccess";
import { usePageMeta } from "../hooks/usePageMeta";

const MAX_KEYS = 5; // matches MAX_KEYS_PER_ACCOUNT in backend/app/apikeys.py

/** Your API keys: make one, copy it once, see how it's used, revoke it. Keys belong to an
 * account, so an open app (no accounts set up) has none. */
export function KeysPage() {
  const { identity } = useAccess();
  const canHaveKeys = identity !== null;
  usePageMeta({ title: "API Keys", noindex: true });

  return (
    <div className="mx-auto max-w-4xl px-4 pb-20 pt-10 sm:px-6 sm:pt-14">
      <p className="eyebrow">Developers</p>
      <h1 className="mt-2 font-serif text-3xl font-semibold tracking-tight text-ink sm:text-4xl">API Keys</h1>
      <p className="mt-2 max-w-2xl text-ink-2 text-pretty">
        Fetch your reports and start new ones from your own code. A key sees exactly what your account sees.{" "}
        <Link to="/docs/api" className="font-medium text-accent-ink hover:underline">
          Read the API docs
        </Link>
        .
      </p>
      {canHaveKeys ? (
        <Keys />
      ) : (
        <div className="card mt-8 flex gap-3 p-6">
          <Lock className="mt-0.5 shrink-0 text-ink-2" />
          <p className="text-ink-2">
            <span className="font-medium text-ink">API keys need an account.</span> Set up Google or email sign-in to
            make one.
          </p>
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
          New Key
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
            className="rounded-xl bg-linear-to-br from-cta to-cta-deep glow px-5 py-2.5 text-sm font-semibold text-on-fill transition enabled:hover:brightness-110 disabled:opacity-60"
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
        Your Keys <span className="tabular font-normal text-ink-2">{keys?.list.length ?? ""}</span>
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
