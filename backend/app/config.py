from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

OPENAI_DEFAULT_BASE_URL = "https://api.openai.com/v1"


class Settings(BaseSettings):
    """Runtime configuration, read from environment variables or a .env file."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    openai_api_key: SecretStr
    # Always explicit: if left to the OpenAI SDK, a blank OPENAI_BASE_URL in the container's
    # environment (Docker env_file sets it to "") becomes a URL-less request.
    openai_base_url: str = OPENAI_DEFAULT_BASE_URL
    tavily_api_key: SecretStr

    # gpt-6-luna is OpenAI's replacement for gpt-4o-mini (shut down 2027-01-14). In a
    # side-by-side run it cited the most sources at about half a cent of LLM cost per report.
    llm_model: str = "gpt-6-luna"
    llm_temperature: float | None = None
    # For reasoning models only (gpt-6-luna, gpt-5.x): "none" | "low" | "medium" | "high".
    # gpt-6-luna accepts temperature 0 only with "none"; above that it runs at temperature 1,
    # so leave LLM_TEMPERATURE empty if you raise it.
    llm_reasoning_effort: str | None = "low"
    # Seconds one OpenAI call may take before it's given up and retried (twice). Whole reports
    # take about 100-160 s, so a call past this has stalled; without it, the OpenAI library waits
    # 10 minutes and one stuck call runs a report out of time.
    llm_timeout_seconds: float = 90.0
    # A different model for one role (empty: LLM_MODEL), with the same OpenAI-compatible API,
    # LLM_REASONING_EFFORT and LLM_TEMPERATURE (so a reasoning model, like LLM_MODEL):
    # - WRITER_MODEL: the report's writer, and its corrections of flagged claims;
    # - FACT_CHECK_MODEL: the fact-checker, in reports, answers and battlecards;
    # - JUDGE_MODEL: the independent judge of the evals and live quality monitoring, and of the
    #   signals evals. A different model from the writer's is what makes the judge independent:
    #   a model shares its blind spots with itself. It changes what precision measures, so set a
    #   new eval baseline after changing it.
    writer_model: str | None = None
    fact_check_model: str | None = None
    judge_model: str | None = None
    # A reasoning effort for one role (empty: LLM_REASONING_EFFORT), on its own model or LLM_MODEL.
    # The fact-checker's is FACT_CHECK_REASONING_EFFORT, below.
    writer_reasoning_effort: str | None = None
    judge_reasoning_effort: str | None = None
    embedding_model: str = "text-embedding-3-small"
    # The model that writes a report's article (app/articles.py); empty: the writer's (WRITER_MODEL,
    # else LLM_MODEL). Its own, so articles can read better than reports need to.
    article_model: str | None = "gpt-6.2-sol"
    # The picture with a report's article (app/articles.py): empty for none. On OPENAI_BASE_URL.
    image_model: str | None = "gpt-image-2.6-sunburst"
    image_quality: str = "medium"  # low, medium or high: cost and time grow with it

    # Which pipeline writes reports (app/pipeline/graph.py):
    #   v1: the planner's searches, a gap review and a second round of searches
    #   v2: one researcher agent per company, in parallel, each choosing its own searches
    pipeline: Literal["v1", "v2"] = "v2"
    # Structured sources a v2 researcher may look up besides the web (app/pipeline/datasources.py),
    # comma-separated: filings (SEC EDGAR), pricing (Internet Archive), jobs (Greenhouse, Lever,
    # Ashby), news (Tavily's news search), apps (App Store), research (OpenAlex), github. Empty:
    # none. All free but news, which uses the Tavily key (about a credit a lookup).
    data_sources: str = "filings,profile,pricing,jobs,news,apps,research,github"
    data_lookups: int = 6  # per researcher; they don't count against the search budget
    # SEC asks automated clients to name themselves; a contact address here is welcome but optional.
    sec_user_agent: str | None = None
    github_token: SecretStr | None = None  # optional: GitHub's limits are low without one

    # v2's budget: searches per researcher, turns per researcher, and a ceiling per report
    target_searches: int = 6
    rival_searches: int = 4
    max_rivals: int = 4
    researcher_turns: int = 5
    # Seconds the researchers have, together (at most half of JOB_TIMEOUT_SECONDS). A researcher
    # still going then is stopped, and the report is written from what the rest found, saying so.
    research_seconds: float = 120.0
    max_searches: int = 24
    team_context_chunks: int = 60  # passages the writer gets in v2 (five companies' worth; v1: max_context_chunks)

    # Research budget (v1)
    max_queries: int = 12
    max_followup_queries: int = 6
    max_research_rounds: int = 2
    search_results_per_query: int = 5
    search_concurrency: int = 4

    # Fact-check (app/pipeline/verify.py): every cited claim is checked against the passages it
    # cites; unsupported ones are sent back to the writer once, then removed if still unsupported.
    fact_check: bool = True
    # Battlecards (app/battlecards.py): made for every rival as soon as a report a Pro (or
    # higher) account asked for is finished, so they open at once and go in the report's PDF.
    prepare_battlecards: bool = True
    fact_check_batch_size: int = 12  # claims per checker call (the calls run in parallel)
    # A reasoning effort for the checker alone; empty: LLM_REASONING_EFFORT. "medium" was stricter
    # but about 15 s slower per report, with no clear gain in 6 test runs (30 Nov 2026).
    fact_check_reasoning_effort: str | None = None
    # A second fact-check on a stronger model (app/pipeline/verify.py): every claim the checker
    # passed is checked again, and the report's prose (headline, summary, overview, conclusion,
    # company descriptions) is checked against the claims. Empty: one check, on FACT_CHECK_MODEL.
    # Keep JUDGE_MODEL on a different model, or the judge stops being independent of it.
    second_check_model: str | None = "gpt-6.3-astra"
    # A trained claim verifier (ml/, docs/VERIFIER.md) beside the LLM checkers: "llm" (the
    # default) doesn't use it; "cascade" lets claims it's confident are backed skip the first
    # LLM checker (the second still checks them); "veto" sends a claim the LLM checkers passed
    # to the writer when it's confident the claim isn't backed. Its thresholds were chosen on
    # validation and come with the model. VERIFIER_PATH: the trained model's folder (from
    # `ml.train --save-model`); it needs the `ml` dependency group and the ml/ package.
    verifier_mode: Literal["llm", "cascade", "veto"] = "llm"
    verifier_path: str | None = None
    # A second judge, from another model family (evals/judges.py): the eval tools use it to check
    # the judge (agreement, kappa, claims the two disagree on). Never the pipeline. Its key:
    # ANTHROPIC_API_KEY here, else the environment, else an `ant auth login` profile.
    anthropic_api_key: SecretStr | None = None
    second_judge_model: str = "claude-opus-5-5"
    second_judge_effort: str = "high"
    # Eval cases run at once (evals/run.py evaluate): each is a whole report, with its own
    # researchers in parallel, so more at once means more calls at once on the model's rate limit.
    eval_concurrency: int = 4

    def role_models(self) -> dict[str, str]:
        """The roles that run on a model other than LLM_MODEL: {"writer": "…", …}."""
        roles = {
            "writer": self.writer_model,
            "fact_check": self.fact_check_model,
            "second_check": self.second_check_model,
            "judge": self.judge_model,
        }
        return {role: model for role, model in roles.items() if model and model != self.llm_model}

    def judge_shares_a_checker(self) -> bool:
        """The judge runs on the same model as a fact-checker: its precision is then that model
        agreeing with itself, not an independent second opinion."""
        judge = self.judge_model or self.llm_model
        checkers = {self.fact_check_model or self.llm_model}
        if self.fact_check and self.second_check_model:
            checkers.add(self.second_check_model)
        return judge in checkers

    def role_efforts(self) -> dict[str, str]:
        """The roles that reason at an effort other than LLM_REASONING_EFFORT, for their whole client
        (the fact-checker's applies per call, in app/pipeline/verify.py)."""
        roles = {"writer": self.writer_reasoning_effort, "judge": self.judge_reasoning_effort}
        return {role: e for role, e in roles.items() if e and e != self.llm_reasoning_effort}

    # Retrieval
    retrieval_k: int = 6
    max_context_chunks: int = 40

    # Service: cache, queue and abuse/cost limits
    redis_url: str = "redis://localhost:6379/0"
    # Release name, e.g. "v0.1.1-c88f300"; set by deploy/compose.production.yaml from COMPETE_VERSION.
    app_version: str = "dev"
    report_ttl_hours: int = 24 * 7
    # How long a company's shared scores are reused by every report that includes it (app/pipeline/scoring.py)
    score_ttl_hours: int = 24 * 7
    # How long each company's research is kept for reports on its rivals to start from (app/pipeline/evidence.py)
    rival_evidence_hours: int = 24
    # The permanent record of every report version (app/archive.py): a SQLite file the
    # worker appends to. Empty: not kept. Production sets /data/archive/reports.sqlite3.
    archive_path: str | None = None
    # Signals (app/signals/): the tracked companies, their snapshots and the changes found, in a
    # SQLite file. Empty: next to the archive (signals.sqlite3); no archive either: signals off.
    signals_path: str | None = None
    # Visitors by IP (app/visitors.py): a SQLite file. Empty: next to the archive (visitors.sqlite3);
    # no archive either: visitors aren't counted.
    visitors_path: str | None = None
    # The admin's own Slack channel (app/visitors.py), an incoming webhook: new visitors, each
    # report asked for, and a summary each morning. Empty: no messages.
    slack_admin_webhook_url: str | None = None
    # Tracked companies a plan allows (app/signals/api.py); each is checked daily.
    pro_tracked: int = 10
    team_tracked: int = 50
    enterprise_tracked: int = 200
    # Nightly off-server backups (app/backup.py) to S3-compatible storage, e.g. DigitalOcean
    # Spaces: endpoint https://<region>.digitaloceanspaces.com, region e.g. nyc3. All set: on.
    backup_s3_endpoint: str | None = None
    backup_s3_region: str | None = None
    backup_s3_bucket: str | None = None
    backup_s3_key_id: str | None = None
    backup_s3_secret: SecretStr | None = None
    backup_keep_days: int = 30
    refresh_after_hours: int = 24  # a cached report can be regenerated once it is this old
    reports_per_ip_per_hour: int = 3
    team_reports_per_hour: int = 10  # the same on Team and Enterprise (app/billing.py)
    reports_per_day: int = 30
    # Credits per plan (app/billing.py; a report is 100): Starter's are for the account's lifetime,
    # the others a month.
    starter_credits_total: int = 200
    pro_credits_per_month: int = 3000
    team_credits_per_month: int = 15000
    executive_credits_per_month: int = 10000
    # People on a team, the owner included (app/teams.py).
    team_seats: int = 10
    # After each new report, an independent judge re-checks a sample of its claims (app/monitoring.py).
    monitor_quality: bool = True
    # Error tracking (app/error_tracking.py): SENTRY_DSN set, the API and both workers send their
    # errors to Sentry; SENTRY_BROWSER_DSN (default: the same) does the site's, through /api/errors.
    # Errors only unless SENTRY_TRACES_SAMPLE_RATE (0 to 1) asks for performance traces too.
    sentry_dsn: str | None = None
    sentry_browser_dsn: str | None = None
    sentry_environment: str = "production"
    sentry_traces_sample_rate: float = 0.0
    # Google Analytics (frontend/src/lib/analytics.ts): the GA4 property's measurement id
    # ("G-XXXXXXXXXX"). Set, the site asks each visitor and loads Google's script only for those
    # who accept; empty: off, and the site never asks.
    ga_measurement_id: str | None = None
    # The site's HTML shell, which /r/{slug} pages for featured reports are built from (app/seo.py):
    # the web container's index.html, reached over the compose network.
    site_shell_url: str = "http://web/index.html"
    enterprise_seats: int = 100
    max_concurrent_jobs: int = 2
    job_timeout_seconds: int = 300

    # Accounts (app/access.py): with Google sign-in or email accounts set up (below), the app
    # needs one, and anyone may sign up. Neither: the app is open (local development).
    # ADMIN_EMAILS: the addresses of the admin's accounts, comma-separated; signed in as one,
    # you see every report and the admin panel.
    admin_emails: str | None = None
    access_cookie_days: int = 30

    # "Sign in with Google" (app/google_auth.py): both set to offer it. PUBLIC_URL is the
    # site's address, for the redirect URI registered with Google; empty: taken from the request.
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    public_url: str | None = None

    # Email-and-password accounts (app/accounts.py), offered next to Google. Confirmation and
    # password-reset codes go out through Resend
    # (resend.com); both set: offered. EMAIL_FROM must be on a domain verified in Resend,
    # e.g. "Compete <sign-in@mail.moosecodes.net>".
    resend_api_key: SecretStr | None = None
    email_from: str | None = None

    # Pro and Team subscriptions through Stripe (app/stripe_billing.py). Both secrets set: the
    # pricing page's Pro and Team buttons open Stripe Checkout. Each plan's two recurring prices
    # are found by their lookup keys, so changing a price is done in Stripe alone (a new price
    # that takes over the key), with no change here.
    stripe_secret_key: SecretStr | None = None
    stripe_webhook_secret: SecretStr | None = None
    stripe_lookup_pro_monthly: str = "compete_pro_monthly"
    stripe_lookup_pro_annual: str = "compete_pro_annual"
    stripe_lookup_team_monthly: str = "compete_team_monthly"
    stripe_lookup_team_annual: str = "compete_team_annual"
    # Executive by card: on once its prices (these lookup keys) exist in Stripe; until then, by request
    stripe_executive: bool = False
    stripe_lookup_executive_monthly: str = "compete_executive_monthly"
    stripe_lookup_executive_annual: str = "compete_executive_annual"
    # With email set up, a finished report (new or regenerated) is emailed as a PDF to the
    # accounts that asked for it (app/report_email.py).
    email_reports: bool = True

    @field_validator(
        "llm_temperature",
        "llm_reasoning_effort",
        "writer_model",
        "fact_check_model",
        "article_model",
        "judge_model",
        "second_check_model",
        "verifier_path",
        "writer_reasoning_effort",
        "judge_reasoning_effort",
        "fact_check_reasoning_effort",
        mode="before",
    )
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator(
        "admin_emails",
        "google_client_id",
        "google_client_secret",
        "public_url",
        "sentry_dsn",
        "sentry_browser_dsn",
        "ga_measurement_id",
        "visitors_path",
        "slack_admin_webhook_url",
        "resend_api_key",
        "email_from",
        "archive_path",
        "stripe_secret_key",
        "stripe_webhook_secret",
        "backup_s3_endpoint",
        "backup_s3_region",
        "backup_s3_bucket",
        "backup_s3_key_id",
        "backup_s3_secret",
        mode="before",
    )
    @classmethod
    def _blank_code_is_none(cls, value: object) -> object:
        return None if value is None or (isinstance(value, str) and not value.strip()) else value

    @field_validator("openai_base_url", mode="before")
    @classmethod
    def _blank_is_default(cls, value: object) -> object:
        return OPENAI_DEFAULT_BASE_URL if value is None or (isinstance(value, str) and not value.strip()) else value

    @property
    def signals_db(self) -> str | None:
        """Where the signals live: SIGNALS_PATH, else next to the archive, else nowhere (off)."""
        if self.signals_path:
            return self.signals_path
        if self.archive_path:
            return str(Path(self.archive_path).parent / "signals.sqlite3")
        return None

    @property
    def visitors_db(self) -> str | None:
        """Where visitors are counted: VISITORS_PATH, else next to the archive, else nowhere (off)."""
        if self.visitors_path:
            return self.visitors_path
        if self.archive_path:
            return str(Path(self.archive_path).parent / "visitors.sqlite3")
        return None

    @field_validator("slack_admin_webhook_url")
    @classmethod
    def _slack_hook(cls, value: str | None) -> str | None:
        if value and not value.startswith("https://hooks.slack.com/"):
            raise ValueError("SLACK_ADMIN_WEBHOOK_URL must be a Slack incoming webhook (https://hooks.slack.com/…)")
        return value

    @field_validator("openai_api_key", "tavily_api_key")
    @classmethod
    def _required(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("is empty; set it in .env or the secrets file")
        return value

    @property
    def google_enabled(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)

    @property
    def backup_enabled(self) -> bool:
        return bool(
            self.backup_s3_endpoint
            and self.backup_s3_region
            and self.backup_s3_bucket
            and self.backup_s3_key_id
            and self.backup_s3_secret
        )

    @property
    def billing_enabled(self) -> bool:
        return bool(self.stripe_secret_key and self.stripe_webhook_secret)

    @property
    def email_enabled(self) -> bool:
        return bool(self.resend_api_key and self.email_from)

    @model_validator(mode="after")
    def _email_needs_both(self) -> "Settings":
        if bool(self.resend_api_key) != bool(self.email_from):
            raise ValueError("Set both RESEND_API_KEY and EMAIL_FROM, or neither")
        if self.email_from and ("\r" in self.email_from or "\n" in self.email_from or "@" not in self.email_from):
            raise ValueError("EMAIL_FROM must be one address, e.g. Compete <sign-in@moosecodes.net>")
        return self

    @model_validator(mode="after")
    def _google_needs_both(self) -> "Settings":
        if bool(self.google_client_id) != bool(self.google_client_secret):
            raise ValueError("Set both GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET, or neither")
        return self

    @property
    def admin_addresses(self) -> frozenset[str]:
        return frozenset(a.strip().lower() for a in (self.admin_emails or "").split(",") if a.strip())

    @model_validator(mode="after")
    def _admin_emails_are_addresses(self) -> "Settings":
        if any("@" not in a or any(c.isspace() for c in a) for a in self.admin_addresses):
            raise ValueError("ADMIN_EMAILS must be email addresses, separated by commas")
        return self

    @model_validator(mode="after")
    def _verifier_needs_a_model(self) -> "Settings":
        if self.verifier_mode != "llm" and not self.verifier_path:
            raise ValueError(f"VERIFIER_MODE={self.verifier_mode} needs VERIFIER_PATH (the trained model's folder)")
        return self

    @model_validator(mode="after")
    def _temperature_needs_no_reasoning(self) -> "Settings":
        # Reasoning models reject a temperature once they reason (effort above "none");
        # fail at startup, where the deploy health check catches it, not on the first report.
        if self.llm_reasoning_effort not in (None, "none") and self.llm_temperature is not None:
            raise ValueError(f"LLM_REASONING_EFFORT={self.llm_reasoning_effort} needs LLM_TEMPERATURE to be empty")
        for role, effort in self.role_efforts().items():
            if effort != "none" and self.llm_temperature is not None:
                raise ValueError(f"{role.upper()}_REASONING_EFFORT={effort} needs LLM_TEMPERATURE to be empty")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
