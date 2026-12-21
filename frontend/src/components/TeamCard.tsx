import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, ApiError } from "../api/client";
import type { TeamState, TeamUsage } from "../api/types";
import { User } from "./icons";

const card = "rounded-2xl border border-line bg-surface p-5 sm:p-6";
const button =
  "inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-3.5 py-1.5 text-sm font-medium text-ink-2 transition hover:border-line-strong hover:text-ink disabled:opacity-50";
const primary =
  "inline-flex items-center gap-1.5 rounded-full bg-linear-to-br from-cta to-cta-deep glow px-4 py-1.5 text-sm font-semibold text-on-fill shadow-sm transition enabled:hover:brightness-110 disabled:opacity-60";
const field =
  "min-w-0 flex-1 rounded-lg border border-line-strong/70 bg-surface px-3 py-1.5 text-sm text-ink outline-none focus:border-accent";

/**
 * Your team (backend/app/teams.py): make one on Team or Enterprise, invite people, see who's
 * on it; or, as a member, see whose team you're on and leave it; or accept an invitation.
 * `onChanged` reloads the account (joining or leaving changes your plan).
 */
export function TeamCard({ onChanged }: { onChanged: () => void }) {
  const [state, setState] = useState<TeamState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api.getTeam().then(setState, () => setState(null));
  }, []);
  useEffect(load, [load]);

  async function act(action: () => Promise<unknown>, changesPlan = false) {
    setBusy(true);
    setError(null);
    try {
      await action();
      load();
      if (changesPlan) onChanged();
    } catch (err) {
      setError(
        err instanceof ApiError || err instanceof Error
          ? err.message
          : "That didn't work. Try again.",
      );
    } finally {
      setBusy(false);
    }
  }

  if (state === null) return null;
  const { team, invitation, can_create } = state;
  const manages = !!team && (team.role === "owner" || !!team.can_manage);
  if (!team && !invitation && !can_create) return null; // nothing to show on Starter or Pro

  return (
    <section aria-labelledby="team-title" className={card}>
      <h2
        id="team-title"
        className="flex items-center gap-2 font-semibold text-ink"
      >
        <User /> Team
      </h2>

      {!team && invitation && (
        <div className="mt-3">
          <p className="text-sm text-ink-2 text-pretty">
            <strong className="text-ink">{invitation.owner_name}</strong>{" "}
            invited you to join{" "}
            <strong className="text-ink">{invitation.team}</strong>. You'd share
            their plan, their credits and each other's reports.
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              className={primary}
              disabled={busy}
              onClick={() => void act(api.acceptInvite, true)}
            >
              Join {invitation.team}
            </button>
            <button
              type="button"
              className={button}
              disabled={busy}
              onClick={() => void act(api.declineInvite)}
            >
              Decline
            </button>
          </div>
        </div>
      )}

      {!team && can_create && (
        <CreateTeam
          busy={busy}
          onCreate={(name) => act(() => api.createTeam(name))}
        />
      )}

      {team && (
        <div className="mt-3">
          <p className="text-sm text-ink-2 text-pretty">
            {team.role === "owner" ? (
              <>
                <strong className="text-ink">{team.name}</strong>: everyone on
                it shares your plan and credits, and can open each
                other's reports.
              </>
            ) : (
              <>
                You're on <strong className="text-ink">{team.name}</strong>. You
                share its plan and credits, and can open your teammates'
                reports.
              </>
            )}
          </p>
          {!team.active && (
            <p
              role="note"
              className="mt-2 rounded-lg bg-surface-2 px-3 py-2 text-sm text-ink-2"
            >
              The team's plan has ended, so nothing is shared right now. It
              comes back when the plan is renewed.
            </p>
          )}

          <p className="mt-4 text-xs font-medium uppercase tracking-wider text-ink-3">
            People · {team.members.length + team.invites.length} of {team.seats}
          </p>
          <ul
            aria-label="Team members"
            className="mt-2 divide-y divide-line rounded-xl border border-line"
          >
            {team.members.map((m) => (
              <li
                key={m.account}
                className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm"
              >
                <span className="min-w-0">
                  <span className="block truncate font-medium text-ink">
                    {m.name}
                    {m.owner && (
                      <span className="ml-1.5 text-xs font-normal text-ink-3">
                        owner
                      </span>
                    )}
                    {m.admin && (
                      <span className="ml-1.5 text-xs font-normal text-ink-3">
                        admin
                      </span>
                    )}
                  </span>
                  <span className="block truncate text-xs text-ink-2">
                    {m.email}
                  </span>
                </span>
                <span className="flex gap-2">
                  {team.role === "owner" && team.admins_allowed && !m.owner && (
                    <button
                      type="button"
                      className={button}
                      disabled={busy}
                      onClick={() =>
                        void act(() =>
                          api.setTeamRole(
                            m.account,
                            m.admin ? "member" : "admin",
                          ),
                        )
                      }
                      aria-label={
                        m.admin
                          ? `Make ${m.name} a member`
                          : `Make ${m.name} an admin`
                      }
                    >
                      {m.admin ? "Remove admin" : "Make admin"}
                    </button>
                  )}
                  {manages &&
                    !m.owner &&
                    (team.role === "owner" || !m.admin) && (
                      <button
                        type="button"
                        className={button}
                        disabled={busy}
                        onClick={() =>
                          void act(() => api.removeMember(m.account))
                        }
                        aria-label={`Remove ${m.name}`}
                      >
                        Remove
                      </button>
                    )}
                </span>
              </li>
            ))}
            {team.invites.map((email) => (
              <li
                key={email}
                className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm"
              >
                <span className="min-w-0">
                  <span className="block truncate text-ink">{email}</span>
                  <span className="block text-xs text-ink-3">
                    Invited, not joined yet
                  </span>
                </span>
                <button
                  type="button"
                  className={button}
                  disabled={busy}
                  onClick={() => void act(() => api.cancelInvite(email))}
                  aria-label={`Cancel the invitation to ${email}`}
                >
                  Cancel
                </button>
              </li>
            ))}
          </ul>

          {manages &&
            team.active &&
            team.members.length + team.invites.length < team.seats && (
              <InviteForm
                busy={busy}
                onInvite={(email) => act(() => api.inviteToTeam(email))}
              />
            )}
          {manages && <Usage />}
          {team.role === "member" && (
            <button
              type="button"
              className={`${button} mt-4`}
              disabled={busy}
              onClick={() => void act(api.leaveTeam, true)}
            >
              Leave {team.name}
            </button>
          )}
        </div>
      )}

      {error && (
        <p role="alert" className="mt-3 text-sm text-critical-ink">
          {error}
        </p>
      )}
    </section>
  );
}

/** This month's reports by person, and the CSV of each one (the owner and admins). */
function Usage() {
  const [usage, setUsage] = useState<TeamUsage | null>(null);
  useEffect(() => {
    api.getTeamUsage().then(setUsage, () => setUsage(null));
  }, []);
  if (!usage || !Array.isArray(usage.people)) return null;
  return (
    <div className="mt-6">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-xs font-medium uppercase tracking-wider text-ink-3">
          Credits this month · {usage.used.toLocaleString("en-US")}
          {usage.limit !== null ? ` of ${usage.limit.toLocaleString("en-US")}` : ""}
        </p>
        <a
          href={`/api/team/usage.csv?month=${usage.month}`}
          className="text-sm font-medium text-accent-ink hover:underline"
          download
        >
          Download CSV
        </a>
      </div>
      <table className="mt-2 w-full text-sm">
        <caption className="sr-only">
          Reports each person ran this month
        </caption>
        <tbody>
          {usage.people.map((p) => (
            <tr key={p.account} className="border-b border-line last:border-0">
              <th scope="row" className="py-1.5 text-left font-normal text-ink">
                {p.name} <span className="text-xs text-ink-3">{p.email}</span>
              </th>
              <td className="tabular py-1.5 text-right text-ink-2">
                {p.reports}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function CreateTeam({
  busy,
  onCreate,
}: {
  busy: boolean;
  onCreate: (name: string) => Promise<void>;
}) {
  const [name, setName] = useState("");
  function submit(event: FormEvent) {
    event.preventDefault();
    if (name.trim()) void onCreate(name.trim());
  }
  return (
    <form onSubmit={submit} className="mt-3">
      <p className="text-sm text-ink-2 text-pretty">
        Your plan includes a team: invite people to share your plan, your
        credits and each other's reports.
      </p>
      <div className="mt-3 flex flex-wrap gap-2">
        <label htmlFor="team-name" className="sr-only">
          Team name
        </label>
        <input
          id="team-name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          maxLength={80}
          placeholder="Team name, e.g. your company"
          className={field}
        />
        <button
          type="submit"
          className={primary}
          disabled={busy || !name.trim()}
        >
          Make the team
        </button>
      </div>
    </form>
  );
}

function InviteForm({
  busy,
  onInvite,
}: {
  busy: boolean;
  onInvite: (email: string) => Promise<void>;
}) {
  const [email, setEmail] = useState("");
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!email.trim()) return;
    await onInvite(email.trim());
    setEmail("");
  }
  return (
    <form
      onSubmit={(e) => void submit(e)}
      className="mt-4 flex flex-wrap gap-2"
    >
      <label htmlFor="invite-email" className="sr-only">
        Email address to invite
      </label>
      <input
        id="invite-email"
        type="email"
        value={email}
        onChange={(e) => setEmail(e.target.value)}
        maxLength={254}
        placeholder="teammate@company.com"
        className={field}
      />
      <button type="submit" className={button} disabled={busy || !email.trim()}>
        Invite
      </button>
      <p className="basis-full text-xs text-ink-3">
        They sign in (or sign up) with that address, then accept on their
        account page.
      </p>
    </form>
  );
}
