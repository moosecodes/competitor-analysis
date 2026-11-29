from functools import lru_cache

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
    embedding_model: str = "text-embedding-3-small"

    # Research budget
    max_queries: int = 12
    max_followup_queries: int = 6
    max_research_rounds: int = 2
    search_results_per_query: int = 5
    search_concurrency: int = 4

    # Retrieval
    retrieval_k: int = 6
    max_context_chunks: int = 40

    # Service: cache, queue and abuse/cost limits
    redis_url: str = "redis://localhost:6379/0"
    # Release name, e.g. "v0.1.1-c88f300"; set by deploy/compose.production.yaml from COMPETE_VERSION.
    app_version: str = "dev"
    report_ttl_hours: int = 24 * 7
    # The permanent record of every report version (app/archive.py): a SQLite file the
    # worker appends to. Empty: not kept. Production sets /data/archive/reports.sqlite3.
    archive_path: str | None = None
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
    reports_per_day: int = 30
    # Monthly new reports per plan (app/billing.py). Guests share one allowance.
    starter_reports_per_month: int = 3
    pro_reports_per_month: int = 30
    team_reports_per_month: int = 150
    guest_reports_per_month: int = 10
    max_concurrent_jobs: int = 2
    job_timeout_seconds: int = 300

    # Access codes (see app/access.py). With either set, the app is locked until a visitor
    # enters a code. ADMIN_CODE also opens the admin panel, where per-person codes are made.
    # Both empty: open to all.
    access_code: SecretStr | None = None
    admin_code: SecretStr | None = None
    access_cookie_days: int = 30
    access_attempts_per_15_min: int = 10  # wrong codes per client before a cool-down

    # "Sign in with Google" after the access code (app/google_auth.py). Both set: visitors
    # choose Google or guest. Either empty: the choice is skipped. PUBLIC_URL is the site's
    # address, for the redirect URI registered with Google; empty: taken from the request.
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    public_url: str | None = None

    # Email-and-password accounts after the access code (app/accounts.py), offered next to
    # Google and guest. Confirmation and password-reset codes go out through Resend
    # (resend.com); both set: offered. EMAIL_FROM must be on a domain verified in Resend,
    # e.g. "Compete <sign-in@mail.moosecodes.net>".
    resend_api_key: SecretStr | None = None
    email_from: str | None = None

    # Pro subscriptions through Stripe (app/stripe_billing.py). All four set: the pricing
    # page's Pro button opens Stripe Checkout. The two prices are recurring prices in Stripe.
    stripe_secret_key: SecretStr | None = None
    stripe_webhook_secret: SecretStr | None = None
    stripe_price_pro_monthly: str | None = None
    stripe_price_pro_annual: str | None = None
    # With email set up, a finished report (new or regenerated) is emailed as a PDF to the
    # signed-in accounts that asked for it (app/report_email.py). Guests aren't emailed.
    email_reports: bool = True

    @field_validator("llm_temperature", "llm_reasoning_effort", mode="before")
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator(
        "access_code",
        "admin_code",
        "google_client_id",
        "google_client_secret",
        "public_url",
        "resend_api_key",
        "email_from",
        "archive_path",
        "stripe_secret_key",
        "stripe_webhook_secret",
        "stripe_price_pro_monthly",
        "stripe_price_pro_annual",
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
        return bool(
            self.stripe_secret_key
            and self.stripe_webhook_secret
            and self.stripe_price_pro_monthly
            and self.stripe_price_pro_annual
        )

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

    @model_validator(mode="after")
    def _admin_code_is_its_own(self) -> "Settings":
        if (
            self.admin_code
            and self.access_code
            and self.admin_code.get_secret_value() == self.access_code.get_secret_value()
        ):
            raise ValueError("ADMIN_CODE must differ from ACCESS_CODE")
        return self

    @model_validator(mode="after")
    def _temperature_needs_no_reasoning(self) -> "Settings":
        # Reasoning models reject a temperature once they reason (effort above "none");
        # fail at startup, where the deploy health check catches it, not on the first report.
        if self.llm_reasoning_effort not in (None, "none") and self.llm_temperature is not None:
            raise ValueError(f"LLM_REASONING_EFFORT={self.llm_reasoning_effort} needs LLM_TEMPERATURE to be empty")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
