import type { ReactNode } from "react";
import { Link } from "react-router";
import { PublicShell } from "../components/PublicShell";
import { useVisitor } from "../hooks/useVisitor";
import { usePageMeta } from "../hooks/usePageMeta";

/**
 * The terms of service and privacy policy (public). They describe what the app actually does;
 * have them reviewed before relying on them, and keep them in step with the code: what's
 * stored and for how long (backend/app/access.py, archive.py, backup.py), the services used,
 * billing (stripe_billing.py) and account deletion (account_delete.py).
 */

const UPDATED = "24 December 2026";

function LegalShell({ title, children }: { title: string; children: ReactNode }) {
  const visitor = useVisitor();
  usePageMeta({ title, description: `Compete's ${title}: what you agree to, and what's kept about you and where.` });
  return (
    <PublicShell visitor={visitor} footnote={`Last updated ${UPDATED}.`}>
      <article className="mx-auto max-w-3xl px-4 pb-24 pt-10 sm:px-6 sm:pt-14">
        <p className="eyebrow">Compete</p>
        <h1 className="mt-2 font-serif text-4xl font-semibold tracking-tight text-ink">{title}</h1>
        <p className="mt-2 text-sm text-ink-2">Last updated {UPDATED}</p>
        <div className="legal mt-8 space-y-8 text-[0.95rem] leading-relaxed text-ink-2 [&_h2]:font-serif [&_h2]:text-xl [&_h2]:font-semibold [&_h2]:text-ink [&_li]:mt-1.5 [&_p]:mt-3 [&_strong]:text-ink [&_ul]:mt-3 [&_ul]:list-disc [&_ul]:pl-5">
          {children}
        </div>
      </article>
    </PublicShell>
  );
}

const contact = (
  <>
    through the{" "}
    <Link to="/pricing?plan=enterprise" className="link">
      contact form
    </Link>
  </>
);

export function TermsPage() {
  return (
    <LegalShell title="Terms of Service">
      <section>
        <h2>The Service</h2>
        <p>
          Compete researches a company you name on the public web with AI agents and writes a competitor analysis with
          its sources. You use it with an account of your own: Google, or an email address and password.
        </p>
      </section>
      <section>
        <h2>Shared Reports and the Front Page</h2>
        <p>
          A company's report is shared: anyone who asks for the same company gets it. The signed-in front page and its
          ticker show news, figures and highlights from the reports on the site, and any customer may add those
          reports to their own. Who asked for a report is never shown. Reports that only paying customers asked for
          are private: they're left out of everyone else's front page, unless the customer who made one chooses to
          show it, or it's made a public sample report. Your research is never used to train AI models.
        </p>
      </section>
      <section>
        <h2>Reports Are AI-Generated</h2>
        <p>
          Reports are written by AI from public sources found at the time of the run. They can be incomplete, out of
          date or wrong, and they are not financial, legal or investment advice. Every claim links to its source: check
          the sources before relying on a report.
        </p>
      </section>
      <section>
        <h2>Your Account</h2>
        <ul>
          <li>Keep your password and API keys secret; you're responsible for what's done with them.</li>
          <li>One account per person. You can delete yours at any time from your account page.</li>
        </ul>
      </section>
      <section>
        <h2>Plans and Billing</h2>
        <ul>
          <li>Plans come with credits: the free plan (Starter) 200 in total, and paid plans a number of credits a month. A report costs 100 credits (a new one, or adding one someone else made), and reading an AI-written article for the first time costs 10; your own and your team's reports, the sample reports, and a run that fails cost nothing, and so, on a paid plan, does the full report on each competitor in a report you created. Unused monthly credits don't carry over.</li>
          <li>Pro is billed in advance, monthly or yearly, by card through Stripe, and renews until you cancel. Cancel any time from your account page; Pro stays on until the end of the period you've paid for. Payments aren't refunded for part of a period, except where the law requires it.</li>
          <li>Team and Enterprise are agreed with us directly.</li>
          <li>We may change prices or plans with at least 30 days' notice by email; a change applies from your next renewal.</li>
        </ul>
      </section>
      <section>
        <h2>Acceptable Use</h2>
        <p>Don't use Compete to break the law, to harass anyone, to get around its limits or access controls, or to overload it. The public API is for your own use within your plan's limits.</p>
      </section>
      <section>
        <h2>Ownership</h2>
        <p>
          You may use the reports you generate for your own business purposes. The service itself, its software and its
          design belong to its operator and may not be copied or resold.
        </p>
      </section>
      <section>
        <h2>Availability and Liability</h2>
        <p>
          Compete is provided as is. We work to keep it running and your data safe, but we don't promise it will always
          be available or error-free. To the extent the law allows, our liability for any claim is limited to what you
          paid us in the 12 months before it.
        </p>
      </section>
      <section>
        <h2>Ending</h2>
        <p>
          You can stop using Compete and delete your account at any time. We may suspend accounts that break these
          terms. We'll tell you by email about changes to these terms before they apply.
        </p>
      </section>
      <section>
        <h2>Contact</h2>
        <p>Questions about these terms: reach us {contact}.</p>
      </section>
    </LegalShell>
  );
}

export function PrivacyPage() {
  return (
    <LegalShell title="Privacy Policy">
      <section>
        <h2>What We Keep</h2>
        <ul>
          <li>
            <strong>Your account:</strong> your email address and name. For email accounts, your password, stored only
            as an Argon2id hash. For Google sign-in, the name and verified email Google shares; we never see your Google
            password. If you set your company, its website and name, to say what each report means for it; on the
            executive plans, your Monday brief, emailed each week and kept for 30 days.
          </li>
          <li>
            <strong>Your use:</strong> sign-ins, visits, reports viewed and generated, each with the IP address and
            browser used, in an activity log kept to its newest 5,000 entries; with your account, the last 50 IP
            addresses you used (how often, and when last), and the browser you last used, until you delete the
            account; for each report you generate, which
            account asked for it and the IP address it was asked for from, kept with that version of the report;
            your monthly report count; your API keys (only a fingerprint of each).
          </li>
          <li>
            <strong>Visits, signed in or not:</strong> for each IP address the site is visited from, how many visits,
            when it was first and last seen, the last page and browser, and the last account signed in from it. Kept to
            understand how the site is used and to spot abuse, and deleted when the address hasn't been seen for a
            year. The site's operator is told in Slack about new visitors, about reports asked for (the company, and
            the name of the account that asked) and in a daily summary.
          </li>
          <li>
            <strong>Your reports:</strong> which reports you ran or opened, and your report history. The reports
            themselves hold nothing about you, and are shared: anyone who asks for the same company gets the same report,
            without seeing who else asked. Signed-in customers' front pages and the ticker show news, figures and
            highlights from the reports on the site, and let them add those reports to their own; never who asked for
            a report, and never a report that only paying customers asked for, unless the customer who made it
            chose to show it, or it's one of the public sample reports. If you make a share link, anyone who has it can read that report (not who
            made the link); you can stop it at any time, and deleting your account stops all of yours. Questions you
            ask about a report aren't stored, only how many you've asked this month; a Slack webhook address you add
            is kept until you remove it.
          </li>
          <li>
            <strong>Billing:</strong> your plan and Stripe customer and subscription IDs. Card details go to Stripe and
            never reach us.
          </li>
        </ul>
      </section>
      <section>
        <h2>Cookies</h2>
        <p>
          The ones the site needs to work: one for who you signed in as, and a short-lived one during Google sign-in.
          And, only if you accept them in the cookie banner, Google Analytics' cookies, which count visits and see how
          the site is used. No advertising cookies. You can change your answer at any time from Cookie settings at the
          foot of every page.
        </p>
      </section>
      <section>
        <h2>Services We Use</h2>
        <ul>
          <li><strong>OpenAI</strong> writes the reports, from the company's website and the web pages found.</li>
          <li><strong>Tavily</strong> searches the web and recent news for them.</li>
          <li>
            <strong>Public data services</strong> (the SEC, the Internet Archive, public job boards, Apple's App
            Store, OpenAlex and GitHub) are asked about the companies being researched. They get the company's name or
            website, never anything about you.
          </li>
          <li><strong>Resend</strong> sends our emails: confirmation codes, password resets and report PDFs.</li>
          <li><strong>Stripe</strong> handles payments.</li>
          <li><strong>Google</strong>, if you sign in with Google.</li>
          <li>
            <strong>Google Analytics</strong>, only if you accept it: which pages are visited (as their kind, such as
            "a report", never the company's name or a share link), and a few actions such as starting a report or
            downloading a PDF. Not your email, your reports or what they say. Google signals and ad personalisation are
            off.
          </li>
          <li><strong>DigitalOcean</strong> hosts the site and stores nightly backups.</li>
          <li>
            <strong>Slack</strong> carries the operator's own notifications: a new visitor's IP address, page and
            browser, and reports asked for.
          </li>
          <li>
            <strong>Sentry</strong> receives error reports when something breaks: what failed and where, with your
            browser type. Not who you are, your email address, or what you were reading.
          </li>
          <li>
            <strong>Have I Been Pwned</strong> checks new passwords against known breaches. Only the first 5 characters
            of a one-way fingerprint of the password are sent, never the password.
          </li>
        </ul>
        <p>None of them get your data to advertise to you, and we don't sell data.</p>
      </section>
      <section>
        <h2>How Long</h2>
        <p>
          Account data is kept until you delete your account. Reports expire from the site after 7 days, and every
          version is also kept in an archive, with nothing about who asked for it. Backups are kept for 30 days.
        </p>
      </section>
      <section>
        <h2>Your Choices</h2>
        <p>
          You can delete your account from your account page: your sign-in, report list and history, watches and API
          keys are deleted, any subscription is cancelled, and your name and email are removed from our logs. Copies in
          backups disappear within 30 days. To get a copy of your data or ask anything else, reach us {contact}.
        </p>
      </section>
    </LegalShell>
  );
}
