"""SMTP transport with environment-aware recipient guards."""

import smtplib
from email.message import EmailMessage

from backend.app.core.config import Settings, get_settings


class SmtpError(Exception):
    """SMTP delivery failure with a stable code and retry classification."""

    def __init__(self, code: str, message: str, *, retryable: bool = True) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.retryable = retryable


def recipient_allowed(address: str, settings: Settings | None = None) -> bool:
    """Only allow allowlisted domains unless external delivery was explicitly enabled."""
    config = settings or get_settings()
    domain = address.rsplit("@", 1)[-1].lower()
    if domain in {entry.lower() for entry in config.smtp_recipient_allowlist}:
        return True
    return bool(config.smtp_allow_external_recipients and config.environment == "production")


def split_recipients(
    addresses: list[str], settings: Settings | None = None
) -> tuple[list[str], list[str]]:
    allowed: list[str] = []
    blocked: list[str] = []
    for address in addresses:
        candidate = (address or "").strip().lower()
        if not candidate or "@" not in candidate:
            continue
        (allowed if recipient_allowed(candidate, settings) else blocked).append(candidate)
    return allowed, blocked


def send_message(
    *, recipients: list[str], subject: str, body: str, settings: Settings | None = None
) -> dict:
    """Deliver one plain-text message through the configured SMTP relay."""
    config = settings or get_settings()
    if not config.smtp_enabled:
        raise SmtpError("smtp_disabled", "SMTP delivery is disabled", retryable=False)
    allowed, blocked = split_recipients(recipients, config)
    if not allowed:
        raise SmtpError(
            "smtp_no_allowed_recipient",
            f"no allowlisted recipient among {len(recipients)} address(es)",
            retryable=False,
        )
    message = EmailMessage()
    message["From"] = config.smtp_from
    message["To"] = ", ".join(allowed)
    message["Subject"] = subject
    message.set_content(body)
    try:
        with smtplib.SMTP(
            config.smtp_host, config.smtp_port, timeout=config.smtp_timeout_seconds
        ) as client:
            client.ehlo()
            if config.smtp_starttls:
                client.starttls()
                client.ehlo()
            if config.smtp_username and config.smtp_password:
                client.login(config.smtp_username, config.smtp_password)
            refused = client.send_message(message, to_addrs=allowed)
    except (smtplib.SMTPException, OSError) as exc:
        raise SmtpError("smtp_transport_error", f"{type(exc).__name__}: {exc}") from exc
    return {
        "accepted": allowed,
        "blocked": blocked,
        "refused": {address: str(reason) for address, reason in (refused or {}).items()},
    }
