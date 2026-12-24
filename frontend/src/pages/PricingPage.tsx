import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { api } from "../api/client";
import type { AccountInfo, PlanRequest, VisitorIdentity } from "../api/types";
import { ArrowLeft, ArrowRight, Check } from "../components/icons";
import { PublicShell } from "../components/PublicShell";
import { useAccount } from "../hooks/useAccount";
import { useVisitor } from "../hooks/useVisitor";
import {
  ANNUAL_SAVING,
  COMPARISON,
  findPlan,
  PLANS,
  priceOf,
  yearlyNote,
  type Billing,
  type Cell,
  type Plan,
} from "../lib/plans";
import { usePageMeta } from "../hooks/usePageMeta";

/**
 * Public (no account needed): the plans, a comparison table and a short checkout. The
 * chosen plan and billing period live in the URL (?plan=pro&billing=annual), so a plan can
 * be linked to directly. Pro and Team are paid through Stripe Checkout once billing is set up
 * (backend/app/stripe_billing.py); until then, and for Enterprise, choosing a
 * plan sends a request.
 */
export function PricingPage() {
  const [params, setParams] = useSearchParams();
  const billing: Billing = params.get("billing") === "annual" ? "annual" : "monthly";
  const selected = findPlan(params.get("plan"));
  const visitor = useVisitor();
  const navigate = useNavigate();

  usePageMeta({
    title: selected ? `Choose ${selected.name}` : "Pricing",
    description:
      "Compete's plans: Starter is free (2 reports), Pro is $39 a month for 30 reports with every rival, the SWOT, risks, recommendations and sources, Team is $149 a month for up to 10 people and 150 reports, and Enterprise is set to your terms.",
    path: "/pricing",
  });

  const update = (changes: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(changes)) {
      if (value === null) next.delete(key);
      else next.set(key, value);
    }
    setParams(next);
    window.scrollTo({ top: 0 });
  };
  // Starter is free: Get Started makes an account (or, signed in already, opens the app).
  const choose = (id: Plan["id"]) => (id === "starter" ? navigate("/signup") : update({ plan: id }));

  return (
    <PublicShell visitor={visitor} footnote="Prices in US dollars. Pro and Team renew until you cancel, and you can cancel any time.">
      {selected ? (
        <Checkout
          plan={selected}
          billing={billing}
          identity={visitor.identity}
          signedIn={visitor.signedIn}
          onBilling={(b) => update({ billing: b })}
          onBack={() => update({ plan: null })}
        />
      ) : (
        <>
          <Plans billing={billing} onBilling={(b) => update({ billing: b })} onChoose={choose} />
          <Comparison onChoose={choose} signedIn={visitor.signedIn} />
          <Faq />
        </>
      )}
    </PublicShell>
  );
}

/* ------------------------------------------------------------------ plans */

function BillingToggle({ billing, onChange }: { billing: Billing; onChange: (b: Billing) => void }) {
  const option = (value: Billing, label: ReactNode) => (
    <button
      type="button"
      role="radio"
      aria-checked={billing === value}
      onClick={() => onChange(value)}
      className="inline-flex items-center gap-2 rounded-full px-4 py-1.5 text-sm font-medium text-ink-2 transition hover:text-ink aria-checked:bg-surface aria-checked:text-ink aria-checked:shadow-[0_1px_3px_rgba(0,0,0,0.12)]"
    >
      {label}
    </button>
  );
  return (
    <div role="radiogroup" aria-label="Billing period" className="inline-flex rounded-full border border-line bg-surface-2/70 p-1">
      {option("monthly", "Monthly")}
      {option(
        "annual",
        <>
          Annual
          <span className="rounded-full bg-accent-soft px-2 py-0.5 text-xs font-semibold text-accent-ink">
            Save up to {ANNUAL_SAVING}%
          </span>
        </>,
      )}
    </div>
  );
}

function Price({ plan, billing, size = "lg" }: { plan: Plan; billing: Billing; size?: "lg" | "md" }) {
  const price = priceOf(plan, billing);
  const big = size === "lg" ? "text-5xl" : "text-4xl";
  if (price === null) return <p className={`font-serif ${big} font-semibold tracking-tight text-ink`}>Custom</p>;
  return (
    <p className="flex items-baseline gap-1.5">
      <span className={`tabular font-serif ${big} font-semibold tracking-tight text-ink`}>${price}</span>
      <span className="text-sm text-ink-2">{price === 0 ? "forever" : "per month"}</span>
    </p>
  );
}

function Plans({
  billing,
  onBilling,
  onChoose,
}: {
  billing: Billing;
  onBilling: (b: Billing) => void;
  onChoose: (id: Plan["id"]) => void;
}) {
  return (
    <section aria-labelledby="pricing-title" className="mx-auto max-w-6xl px-4 pb-16 pt-10 sm:px-6 sm:pt-16">
      <div className="landing-rise mx-auto max-w-2xl text-center">
        <p className="eyebrow">Pricing</p>
        <h1 id="pricing-title" className="mt-3 font-serif text-4xl font-semibold tracking-tight text-ink text-balance sm:text-6xl">
          Know Where You Stand, <span className="landing-gradient-text">Every Month.</span>
        </h1>
        <p className="mx-auto mt-5 max-w-xl text-lg text-ink-2 text-pretty">
          Every plan gets live research by a team of AI agents, a radar and ranking of the rivals, and a fact-checked
          source for every claim. Plans differ in how many reports you run, how many rivals and people they cover, and
          in watching companies and the API.
        </p>
        <div className="mt-8">
          <BillingToggle billing={billing} onChange={onBilling} />
        </div>
      </div>

      <ul className="mt-12 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
        {PLANS.map((plan) => (
          <li
            key={plan.id}
            className={`relative flex flex-col rounded-3xl border bg-surface p-6 ${
              plan.popular
                ? "border-accent shadow-[0_24px_60px_-28px_var(--accent)] ring-1 ring-accent"
                : "border-line"
            }`}
          >
            {plan.popular && (
              <span className="absolute -top-3 left-6 rounded-full bg-accent px-3 py-1 text-xs font-semibold text-on-fill">
                Most popular
              </span>
            )}
            <h2 className="text-lg font-semibold text-ink">{plan.name}</h2>
            <p className="mt-1 text-sm text-ink-2 sm:min-h-15">{plan.blurb}</p>
            <div className="mt-6">
              <Price plan={plan} billing={billing} />
              <p className="mt-1 h-5 text-xs text-ink-3">
                {billing === "annual" ? yearlyNote(plan) : plan.monthly ? "Billed monthly" : null}
              </p>
            </div>
            <button
              type="button"
              onClick={() => onChoose(plan.id)}
              aria-label={`${plan.cta}: ${plan.name} plan`}
              className={`mt-6 inline-flex items-center justify-center gap-2 rounded-xl px-4 py-2.5 text-sm font-semibold transition ${
                plan.popular
                  ? "bg-linear-to-br from-cta to-cta-deep glow text-on-fill shadow-[0_6px_16px_-6px_var(--cta)] hover:brightness-110"
                  : "border border-line-strong/70 text-ink hover:bg-surface-2"
              }`}
            >
              {plan.cta} <ArrowRight width={14} height={14} />
            </button>
            <ul className="mt-6 space-y-2.5 border-t border-line pt-6 text-sm">
              {plan.features.map((f) => (
                <li key={f} className="flex gap-2.5 text-ink-2">
                  <Check className="mt-0.5 shrink-0 text-accent" width={15} height={15} />
                  {f}
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </section>
  );
}

/* ------------------------------------------------------------------ comparison */

function CellValue({ value }: { value: Cell }) {
  if (value === true) {
    return (
      <>
        <Check className="mx-auto text-accent" width={16} height={16} />
        <span className="sr-only">Included</span>
      </>
    );
  }
  if (value === false) {
    return (
      <>
        <span aria-hidden className="text-ink-3">
          –
        </span>
        <span className="sr-only">Not included</span>
      </>
    );
  }
  return <span className="text-ink">{value}</span>;
}

function Comparison({ onChoose, signedIn }: { onChoose: (id: Plan["id"]) => void; signedIn: boolean }) {
  // Executive is paid by card where its prices are set up (the server says so); else by request.
  const { account } = useAccount(signedIn);
  const executiveByCard = account?.executive_checkout === true;
  const shown = (label: string, value: Cell, i: number): Cell =>
    label === "Billing" && PLANS[i]!.id === "executive" && executiveByCard ? "Card, monthly or yearly" : value;
  return (
    <section aria-labelledby="compare-title" className="mx-auto max-w-6xl px-4 py-16 sm:px-6">
      <h2 id="compare-title" className="text-center font-serif text-3xl font-semibold tracking-tight text-ink sm:text-4xl">
        Compare Plans
      </h2>
      <div className="mt-10 overflow-x-auto rounded-2xl border border-line bg-surface">
        <table className="w-full min-w-[44rem] border-collapse text-sm">
          <caption className="sr-only">What each plan includes</caption>
          <thead>
            <tr className="border-b border-line">
              <th scope="col" className="w-[30%] p-4 text-left font-medium text-ink-2">
                <span className="sr-only">Feature</span>
              </th>
              {PLANS.map((plan) => (
                <th key={plan.id} scope="col" className={`p-4 text-center ${plan.popular ? "bg-accent-soft/50" : ""}`}>
                  <span className="block font-semibold text-ink">{plan.name}</span>
                  <button
                    type="button"
                    onClick={() => onChoose(plan.id)}
                    className="mt-1 text-xs font-medium text-accent-ink hover:underline"
                    aria-label={`${plan.cta}: ${plan.name} plan`}
                  >
                    {plan.cta}
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          {COMPARISON.map((group) => (
            <tbody key={group.group}>
              <tr>
                <th
                  scope="colgroup"
                  colSpan={PLANS.length + 1}
                  className="eyebrow bg-surface-2/60 px-4 py-2 text-left text-[0.68rem]"
                >
                  {group.group}
                </th>
              </tr>
              {group.rows.map((row) => (
                <tr key={row.label} className="border-t border-line">
                  <th scope="row" className="p-4 text-left font-normal text-ink-2">
                    {row.label}
                  </th>
                  {row.values.map((value, i) => (
                    <td key={PLANS[i]!.id} className={`p-4 text-center ${PLANS[i]!.popular ? "bg-accent-soft/50" : ""}`}>
                      <CellValue value={shown(row.label, value, i)} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          ))}
        </table>
      </div>
    </section>
  );
}

const FAQ: [string, string][] = [
  [
    "How do credits work?",
    "Each plan comes with credits. A report costs 100: one company researched end to end (planning, a team of researcher agents searching the live web, the written report, and a fact-check of every cited claim), or adding a report someone else already made, since it's then yours. Reading an AI-written article for the first time costs 10. Opening your own or your team's reports, reading an article again, the sample reports and their articles are free, and a failed run gives its credits back.",
  ],
  [
    "What do I get for free?",
    "Starter includes 200 credits in total, not per month (2 reports), with no card needed. Each report shows the company and its two closest rivals; the extra rivals, the SWOT, risks, recommendations and the sources are part of Pro. The sample reports are always free to read. Upgrade to Pro for 3,000 credits a month and the full report.",
  ],
  [
    "How does billing work?",
    "Pro and Team are paid by card through Stripe, monthly or yearly, and renew until you cancel. Cancel or switch plans any time from your account page: your plan stays on until the end of the period you've paid for. Enterprise is set up with us directly, by invoice.",
  ],
  [
    "What's a watched company?",
    "On Pro, you can watch up to 5 companies. Each one is researched again every month and you get an email with what changed (scores, rivals, the headline) and the new PDF. Each re-run costs a report's 100 credits.",
  ],
  [
    "Where does the information come from?",
    "Live web search at the time you run the report, read by AI agents that check their own gaps. Every claim links to the source it came from, so you can verify it.",
  ],
  [
    "Can I change plans later?",
    "Yes, up or down at any time. Unused credits don't roll over between months. If you go back to Starter, you have whatever was left of your 200 free credits.",
  ],
];

function Faq() {
  return (
    <section aria-labelledby="faq-title" className="mx-auto max-w-3xl px-4 pb-24 pt-8 sm:px-6">
      <h2 id="faq-title" className="text-center font-serif text-3xl font-semibold tracking-tight text-ink">
        Questions
      </h2>
      <div className="mt-8 divide-y divide-line rounded-2xl border border-line bg-surface">
        {FAQ.map(([question, answer]) => (
          <details key={question} className="group p-5">
            <summary className="flex cursor-pointer list-none items-center justify-between gap-4 font-medium text-ink">
              {question}
              <span aria-hidden className="text-ink-3 transition group-open:rotate-45">
                +
              </span>
            </summary>
            <p className="mt-3 text-sm leading-relaxed text-ink-2">{answer}</p>
          </details>
        ))}
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ checkout */

const PLAN_NAMES: Record<string, string> = { pro: "Pro", executive: "Executive", team: "Team", enterprise: "Enterprise" };

function Checkout({
  plan,
  billing,
  identity,
  signedIn: hasSession,
  onBilling,
  onBack,
}: {
  plan: Plan;
  billing: Billing;
  identity: VisitorIdentity | null;
  signedIn: boolean;
  onBilling: (b: Billing) => void;
  onBack: () => void;
}) {
  // With billing set up, Pro and Team go to Stripe Checkout instead of the request form.
  const { account } = useAccount(hasSession);
  const byCard = plan.id === "pro" || plan.id === "team" || (plan.id === "executive" && account?.executive_checkout === true);
  if (byCard && account?.billing_enabled) {
    return <ProCheckout plan={plan} billing={billing} account={account} identity={identity} onBilling={onBilling} onBack={onBack} />;
  }
  return <RequestPlan plan={plan} billing={billing} identity={identity} onBilling={onBilling} onBack={onBack} />;
}

/** Pro or Team, paid by card: a summary, then off to Stripe Checkout. */
function ProCheckout({
  plan,
  billing,
  account,
  identity,
  onBilling,
  onBack,
}: {
  plan: Plan;
  billing: Billing;
  account: AccountInfo;
  identity: VisitorIdentity | null;
  onBilling: (b: Billing) => void;
  onBack: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const alreadyPaid = ["pro", "executive", "team", "enterprise"].includes(account.plan.plan);

  async function pay() {
    setBusy(true);
    setError(null);
    try {
      const which = plan.id === "team" || plan.id === "executive" ? plan.id : "pro";
      window.location.assign((await api.startCheckout(billing, which)).url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't open checkout. Try again.");
      setBusy(false);
    }
  }

  return (
    <section className="mx-auto max-w-5xl px-4 pb-24 pt-8 sm:px-6 sm:pt-12">
      <button type="button" onClick={onBack} className="inline-flex items-center gap-1.5 text-sm text-ink-2 hover:text-ink">
        <ArrowLeft /> All plans
      </button>
      <h1 className="mt-6 font-serif text-4xl font-semibold tracking-tight text-ink">Get {plan.name}</h1>
      <div className="mt-8 grid grid-cols-1 gap-6 lg:grid-cols-[1fr_1.2fr]">
        <aside aria-label="Your plan" className="h-fit rounded-3xl border border-accent/50 bg-surface p-6 ring-1 ring-accent/30">
          <p className="eyebrow">Your plan</p>
          <h2 className="mt-2 text-2xl font-semibold text-ink">{plan.name}</h2>
          <div className="mt-5">
            <Price plan={plan} billing={billing} size="md" />
            {billing === "annual" && yearlyNote(plan) && <p className="mt-1 text-xs text-ink-3">{yearlyNote(plan)}</p>}
          </div>
          <div className="mt-5">
            <BillingToggle billing={billing} onChange={onBilling} />
          </div>
          <ul className="mt-6 space-y-2 border-t border-line pt-5 text-sm">
            {plan.features.map((f) => (
              <li key={f} className="flex gap-2.5 text-ink-2">
                <Check className="mt-0.5 shrink-0 text-accent" width={15} height={15} />
                {f}
              </li>
            ))}
          </ul>
        </aside>
        <div className="rounded-3xl border border-line bg-surface p-6 sm:p-8">
          {alreadyPaid ? (
            <>
              <h2 className="text-lg font-semibold text-ink">You're Already on {PLAN_NAMES[account.plan.plan] ?? "a Paid Plan"}</h2>
              <p className="mt-2 text-sm text-ink-2">Change your card, billing period or plan from your account page.</p>
              <Link to="/account" className="mt-6 inline-flex items-center gap-2 rounded-xl bg-ink px-5 py-3 font-medium text-plane hover:opacity-90">
                Your account <ArrowRight />
              </Link>
            </>
          ) : (
            <>
              <h2 className="text-lg font-semibold text-ink">Pay Securely With Stripe</h2>
              <p className="mt-2 text-sm text-ink-2 text-pretty">
                You'll enter your card on Stripe's checkout page, then come back to Compete with {plan.name} switched on for{" "}
                <span className="font-medium text-ink">{identity?.email}</span>. It renews{" "}
                {billing === "annual" ? "yearly" : "monthly"} until you cancel, which you can do any time from your account
                page.
              </p>
              <button
                type="button"
                onClick={() => void pay()}
                disabled={busy}
                className="mt-6 inline-flex w-full items-center justify-center gap-2 rounded-xl bg-linear-to-br from-cta to-cta-deep glow px-5 py-3.5 font-semibold text-on-fill shadow-sm transition enabled:hover:brightness-110 disabled:opacity-60"
              >
                {busy ? "Opening checkout…" : `Continue to payment`} <ArrowRight />
              </button>
              {error && (
                <p role="alert" className="mt-3 text-sm text-critical-ink">
                  {error}
                </p>
              )}
              <p className="mt-4 text-xs text-ink-3">
                By subscribing you agree to the{" "}
                <Link to="/terms" className="underline underline-offset-2">
                  terms
                </Link>
                .
              </p>
            </>
          )}
        </div>
      </div>
    </section>
  );
}

/** Team and Enterprise (and Pro before billing is set up): a request we follow up by email. */
function RequestPlan({
  plan,
  billing,
  identity,
  onBilling,
  onBack,
}: {
  plan: Plan;
  billing: Billing;
  identity: VisitorIdentity | null;
  onBilling: (b: Billing) => void;
  onBack: () => void;
}) {
  // Untouched (null) fields show what a Google or email sign-in says about the visitor.
  const signedIn = identity;
  const [typedEmail, setEmail] = useState<string | null>(null);
  const [typedName, setName] = useState<string | null>(null);
  const email = typedEmail ?? signedIn?.email ?? "";
  const name = typedName ?? signedIn?.name ?? "";
  const [company, setCompany] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<PlanRequest | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    heading.current?.focus();
  }, [done]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const saved = await api.requestPlan({
        plan: plan.id,
        billing,
        email,
        name: name || undefined,
        company: company || undefined,
        note: note || undefined,
      });
      setDone(saved);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't send your request. Try again.");
    } finally {
      setBusy(false);
    }
  }

  if (done) {
    return (
      <section className="mx-auto max-w-xl px-4 py-20 text-center sm:px-6">
        <span className="mx-auto grid size-14 place-items-center rounded-full bg-accent text-on-fill">
          <Check width={26} height={26} strokeWidth={2.2} />
        </span>
        <h1 ref={heading} tabIndex={-1} className="mt-6 font-serif text-4xl font-semibold tracking-tight text-ink outline-none">
          Thanks, We'll Be in Touch
        </h1>
        <p className="mt-3 text-lg text-ink-2 text-pretty">
          We'll email <span className="font-medium text-ink">{done.email}</span> to set up {plan.name}
          {plan.monthly ? ` (${billing})` : ""}. Nothing has been charged.
        </p>
        <div className="mt-8 flex flex-wrap justify-center gap-3">
          <Link
            to="/"
            className="inline-flex items-center gap-2 rounded-xl bg-ink px-5 py-3 font-medium text-plane transition hover:opacity-90"
          >
            Go to Compete <ArrowRight />
          </Link>
          <button
            type="button"
            onClick={onBack}
            className="inline-flex items-center gap-2 rounded-xl border border-line-strong/70 bg-surface px-5 py-3 font-medium text-ink transition hover:bg-surface-2"
          >
            Back to pricing
          </button>
        </div>
      </section>
    );
  }

  const field =
    "mt-1.5 w-full rounded-xl border border-line-strong/70 bg-surface px-3.5 py-2.5 text-ink outline-none transition placeholder:text-ink-3 focus:border-accent focus:ring-2 focus:ring-accent/30";
  return (
    <section className="mx-auto max-w-5xl px-4 pb-24 pt-8 sm:px-6 sm:pt-12">
      <button type="button" onClick={onBack} className="inline-flex items-center gap-1.5 text-sm text-ink-2 hover:text-ink">
        <ArrowLeft /> All plans
      </button>
      <h1 ref={heading} tabIndex={-1} className="mt-6 font-serif text-4xl font-semibold tracking-tight text-ink outline-none">
        {plan.id === "enterprise" ? "Talk to Us About Enterprise" : `Get ${plan.name}`}
      </h1>

      <div className="mt-8 grid grid-cols-1 gap-6 lg:grid-cols-[1fr_1.2fr]">
        <aside aria-label="Your plan" className="h-fit rounded-3xl border border-accent/50 bg-surface p-6 ring-1 ring-accent/30">
          <p className="eyebrow">Your plan</p>
          <h2 className="mt-2 text-2xl font-semibold text-ink">{plan.name}</h2>
          <p className="mt-1 text-sm text-ink-2">{plan.blurb}</p>
          <div className="mt-5">
            <Price plan={plan} billing={billing} size="md" />
            {billing === "annual" && yearlyNote(plan) && <p className="mt-1 text-xs text-ink-3">{yearlyNote(plan)}</p>}
          </div>
          {plan.monthly ? (
            <div className="mt-5">
              <BillingToggle billing={billing} onChange={onBilling} />
            </div>
          ) : null}
          <ul className="mt-6 space-y-2 border-t border-line pt-5 text-sm">
            {plan.features.map((f) => (
              <li key={f} className="flex gap-2.5 text-ink-2">
                <Check className="mt-0.5 shrink-0 text-accent" width={15} height={15} />
                {f}
              </li>
            ))}
          </ul>
          <p className="mt-6 rounded-xl bg-surface-2/70 p-3 text-xs leading-relaxed text-ink-2">
            Nothing is charged now: we'll email you to set {plan.name} up.
          </p>
        </aside>

        <form onSubmit={submit} className="rounded-3xl border border-line bg-surface p-6 sm:p-8">
          <h2 className="text-lg font-semibold text-ink">Your Details</h2>
          <div className="mt-5 space-y-4">
            <label className="block text-sm font-medium text-ink">
              Work email
              <input
                type="email"
                required
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                maxLength={254}
                className={field}
                placeholder="you@company.com"
              />
            </label>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <label className="block text-sm font-medium text-ink">
                Name <span className="font-normal text-ink-3">(optional)</span>
                <input autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} className={field} />
              </label>
              <label className="block text-sm font-medium text-ink">
                Company <span className="font-normal text-ink-3">(optional)</span>
                <input
                  autoComplete="organization"
                  value={company}
                  onChange={(e) => setCompany(e.target.value)}
                  maxLength={120}
                  className={field}
                />
              </label>
            </div>
            <label className="block text-sm font-medium text-ink">
              {plan.id === "enterprise" ? "What do you need?" : "Anything we should know?"}{" "}
              <span className="font-normal text-ink-3">(optional)</span>
              <textarea
                rows={3}
                value={note}
                onChange={(e) => setNote(e.target.value)}
                maxLength={1000}
                className={field}
                placeholder={plan.id === "enterprise" ? "Team size, data sources, security requirements…" : "Which markets you track, for example"}
              />
            </label>
          </div>
          {error && (
            <p role="alert" className="mt-4 text-sm text-critical-ink">
              {error}
            </p>
          )}
          <button
            type="submit"
            disabled={busy}
            className="mt-6 inline-flex w-full items-center justify-center gap-2 rounded-xl bg-linear-to-br from-cta to-cta-deep glow px-5 py-3 font-semibold text-on-fill shadow-[0_6px_16px_-6px_var(--cta)] transition enabled:hover:brightness-110 disabled:cursor-wait disabled:opacity-80"
          >
            {busy ? "Sending…" : plan.id === "enterprise" ? "Send" : `Reserve ${plan.name}`}
            {!busy && <ArrowRight />}
          </button>
        </form>
      </div>
    </section>
  );
}
