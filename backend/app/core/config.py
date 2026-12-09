import base64
import binascii
from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TRADEFLOW_", extra="ignore")
    environment: Literal["development", "test", "verification", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    database_url: str | None = None
    session_hours: int = 12
    cookie_secure: bool = True
    allowed_origins: list[str] = []
    trusted_hosts: list[str] = ["localhost", "127.0.0.1"]
    expose_api_docs: bool = False
    seed_enabled: bool = False
    document_root: str = "/var/lib/tradeflow/documents"
    document_max_bytes: int = 25 * 1024 * 1024
    document_max_pages: int = 100
    document_allowed_extensions: list[str] = [
        ".pdf",
        ".png",
        ".jpg",
        ".jpeg",
        ".tif",
        ".tiff",
        ".xlsx",
        ".csv",
    ]
    document_ocr_engine: Literal["tesseract"] = "tesseract"
    document_ocr_languages: list[str] = ["eng"]
    document_ocr_timeout_seconds: int = 120
    document_ocr_render_dpi: int = 300
    document_job_timeout_seconds: int = 900
    document_job_max_attempts: int = 3
    document_worker_poll_seconds: float = 1.0
    document_worker_id: str = "worker-1"
    integration_root: str = "/var/lib/tradeflow/integrations"
    integration_secret_key: str | None = None
    integration_allowed_hosts: list[str] = []
    integration_allow_private_networks: bool = False
    integration_max_response_bytes: int = 8 * 1024 * 1024
    integration_max_file_bytes: int = 32 * 1024 * 1024
    integration_max_records: int = 20000
    integration_execution_timeout_seconds: int = 300
    integration_worker_poll_seconds: float = 2.0
    integration_worker_id: str = "integration-worker-1"
    integration_job_max_attempts: int = 3
    integration_scheduler_enabled: bool = True
    integration_price_threshold_percent: Decimal = Decimal("15")
    integration_lead_time_threshold_days: int = 14
    integration_auto_apply: bool = False
    backup_state_path: str = "/var/lib/tradeflow/backups/last-backup.json"
    operations_worker_id: str = "operations-worker-1"
    operations_poll_seconds: float = 5.0
    operations_job_batch: int = 5
    operations_enabled: bool = True
    smtp_enabled: bool = False
    smtp_host: str = "smtp.tradeflow.invalid"
    smtp_port: int = 2525
    smtp_from: str = "notifications@tradeflow.invalid"
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_starttls: bool = False
    smtp_timeout_seconds: int = 10
    smtp_max_attempts: int = 3
    smtp_allow_external_recipients: bool = False
    smtp_recipient_allowlist: list[str] = ["tradeflow.invalid", "example.invalid"]
    notification_escalation_minutes: int = 60
    retention_deletion_enabled: bool = False
    test_account_alignment_enabled: bool = False
    procurement_base_currency: str = "USD"
    procurement_tolerance_percent: Decimal = Decimal("0.50")
    procurement_price_reapproval_percent: Decimal = Decimal("5.00")
    procurement_rate_stale_days: int = 3
    procurement_prevent_self_approval: bool = True
    fx_provider: Literal["reference", "ecb"] = "reference"
    fx_ecb_url: str = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
    fx_max_backfill_days: int = 30
    fx_ingest_timeout_seconds: int = 15
    logistics_tracking_stale_hours: int = 24
    logistics_delay_tolerance_days: int = 0
    logistics_cost_tolerance_percent: Decimal = Decimal("0.50")
    reporting_rate_stale_days: int = 7
    reporting_max_export_rows: int = 20000
    reporting_max_span_days: int = 731

    def decoded_secret_key(self) -> bytes:
        """Decode the configured base64 AES-256 integration secret key."""
        if not self.integration_secret_key:
            raise ValueError("integration_secret_key is not configured")
        try:
            key = base64.b64decode(self.integration_secret_key, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("integration_secret_key must be valid base64") from exc
        if len(key) != 32:
            raise ValueError("integration_secret_key must decode to exactly 32 bytes")
        return key

    def validate_secret_key(self) -> None:
        self.decoded_secret_key()

    @model_validator(mode="after")
    def secure_environment(self) -> "Settings":
        if self.session_hours < 1 or self.session_hours > 168:
            raise ValueError("session_hours must be 1..168")
        if self.document_max_bytes < 1024 or self.document_max_bytes > 200 * 1024 * 1024:
            raise ValueError("document_max_bytes must be 1 KiB..200 MiB")
        if self.document_max_pages < 1 or self.document_max_pages > 1000:
            raise ValueError("document_max_pages must be 1..1000")
        if self.document_ocr_timeout_seconds < 5 or self.document_ocr_timeout_seconds > 900:
            raise ValueError("document_ocr_timeout_seconds must be 5..900")
        if not self.document_allowed_extensions:
            raise ValueError("document_allowed_extensions must not be empty")
        if not 1024 <= self.integration_max_response_bytes <= 64 * 1024 * 1024:
            raise ValueError("integration_max_response_bytes must be 1 KiB..64 MiB")
        if not 1024 <= self.integration_max_file_bytes <= 128 * 1024 * 1024:
            raise ValueError("integration_max_file_bytes must be 1 KiB..128 MiB")
        if not 1 <= self.integration_max_records <= 200000:
            raise ValueError("integration_max_records must be 1..200000")
        if not 5 <= self.integration_execution_timeout_seconds <= 3600:
            raise ValueError("integration_execution_timeout_seconds must be 5..3600")
        if not 0 <= self.integration_price_threshold_percent <= 100:
            raise ValueError("integration_price_threshold_percent must be 0..100")
        if self.procurement_base_currency not in {"USD", "HKD", "CNY", "EUR"}:
            raise ValueError("procurement_base_currency must be a supported currency")
        if not 0 <= self.procurement_tolerance_percent <= 100:
            raise ValueError("procurement_tolerance_percent must be 0..100")
        if not 0 <= self.procurement_price_reapproval_percent <= 100:
            raise ValueError("procurement_price_reapproval_percent must be 0..100")
        if not 1 <= self.procurement_rate_stale_days <= 30:
            raise ValueError("procurement_rate_stale_days must be 1..30")
        if not 1 <= self.fx_max_backfill_days <= 365:
            raise ValueError("fx_max_backfill_days must be 1..365")
        if not 1 <= self.fx_ingest_timeout_seconds <= 120:
            raise ValueError("fx_ingest_timeout_seconds must be 1..120")
        if not 0 <= self.integration_lead_time_threshold_days <= 365:
            raise ValueError("integration_lead_time_threshold_days must be 0..365")
        if self.environment == "production":
            if not self.database_url or not self.database_url.startswith("postgresql+psycopg://"):
                raise ValueError("production requires a PostgreSQL connection")
            if not self.cookie_secure or self.seed_enabled or self.expose_api_docs:
                raise ValueError("insecure production configuration")
            if any(not origin.startswith("https://") for origin in self.allowed_origins):
                raise ValueError("production origins require HTTPS")
            self.validate_secret_key()
            if self.integration_allow_private_networks:
                raise ValueError("production must not allow private network integration targets")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
