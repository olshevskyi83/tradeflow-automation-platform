"""Phase 9 tests: notification persistence, deduplication, SMTP delivery and escalation."""

import asyncio
import socket
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.models import Notification
from backend.app.notifications import delivery as delivery_service
from backend.app.notifications import service as notification_service
from backend.app.notifications.smtp import SmtpError, send_message


class SmtpSink:
    """Minimal in-process SMTP server collecting messages for assertions."""

    def __init__(self) -> None:
        self.messages: list[dict] = []
        self._server: asyncio.AbstractServer | None = None
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, daemon=True)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._start())
        self._loop.run_forever()

    async def _start(self) -> None:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", self.port)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async def send(line: str) -> None:
            writer.write((line + "\r\n").encode())
            await writer.drain()

        await send("220 sink ready")
        sender = ""
        recipients: list[str] = []
        data_mode = False
        buffer: list[str] = []
        while True:
            raw = await reader.readline()
            if not raw:
                break
            line = raw.decode().rstrip("\r\n")
            if data_mode:
                if line == ".":
                    data_mode = False
                    self.messages.append(
                        {
                            "sender": sender,
                            "recipients": list(recipients),
                            "message": "".join(buffer),
                        }
                    )
                    buffer = []
                    recipients = []
                    await send("250 queued")
                else:
                    buffer.append(line + "\n")
                continue
            verb = line.split(" ", 1)[0].upper()
            if verb in {"EHLO", "HELO"}:
                await send("250 sink")
            elif verb == "MAIL":
                sender = line.split(":", 1)[-1].strip().strip("<>")
                await send("250 ok")
            elif verb == "RCPT":
                recipients.append(line.split(":", 1)[-1].strip().strip("<>"))
                await send("250 ok")
            elif verb == "DATA":
                data_mode = True
                await send("354 go ahead")
            elif verb == "QUIT":
                await send("221 bye")
                break
            else:
                await send("250 ok")
        writer.close()

    def start(self) -> "SmtpSink":
        self._thread.start()
        for _ in range(100):
            if self._server is not None:
                break
            time.sleep(0.02)
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._loop.call_soon_threadsafe(self._server.close)
        self._loop.call_soon_threadsafe(self._loop.stop)


@pytest.fixture
def smtp_sink(monkeypatch: pytest.MonkeyPatch) -> SmtpSink:
    sink = SmtpSink().start()
    settings = get_settings()
    monkeypatch.setattr(settings, "smtp_enabled", True)
    monkeypatch.setattr(settings, "smtp_host", "127.0.0.1")
    monkeypatch.setattr(settings, "smtp_port", sink.port)
    monkeypatch.setattr(settings, "smtp_username", None)
    monkeypatch.setattr(settings, "smtp_password", None)
    monkeypatch.setattr(settings, "smtp_from", "notifications@tradeflow.invalid")
    monkeypatch.setattr(settings, "smtp_recipient_allowlist", ["tradeflow.invalid"])
    yield sink
    sink.stop()


def test_publish_deduplicates_by_key(client: TestClient, db: Session) -> None:
    org = db.info["org1"].id
    key = f"test:{uuid.uuid4()}"
    first, created = notification_service.publish(
        db,
        organization_id=org,
        category="logistics",
        severity="high",
        title="Delay detected",
        body="Shipment is late",
        dedupe_key=key,
    )
    second, created_again = notification_service.publish(
        db,
        organization_id=org,
        category="logistics",
        severity="high",
        title="Delay detected",
        body="Shipment is late",
        dedupe_key=key,
    )
    assert created is True
    assert created_again is False
    assert first.id == second.id
    assert db.query(Notification).filter_by(dedupe_key=key).count() == 1


def test_delivery_sends_real_message_to_local_smtp(
    client: TestClient, db: Session, smtp_sink: SmtpSink
) -> None:
    org = db.info["org1"].id
    notification, _ = notification_service.publish(
        db,
        organization_id=org,
        category="operations",
        severity="high",
        title="Job failed",
        body="fx_rates job failed",
        dedupe_key=f"smtp:{uuid.uuid4()}",
        recipient_role="Administrator",
    )
    notification.recipient_email = "ops@tradeflow.invalid"
    db.flush()
    summary = delivery_service.dispatch_pending(db, organization_id=org)
    assert summary["delivered"] == 1
    assert notification.delivery_status == "delivered"
    assert notification.delivered_at is not None
    assert smtp_sink.messages, "the SMTP sink must have received the message"
    message = smtp_sink.messages[-1]
    assert message["recipients"] == ["ops@tradeflow.invalid"]


def test_delivery_blocks_non_allowlisted_recipients(
    client: TestClient, db: Session, smtp_sink: SmtpSink
) -> None:
    org = db.info["org1"].id
    notification, _ = notification_service.publish(
        db,
        organization_id=org,
        category="operations",
        severity="high",
        title="Blocked recipient",
        body="client address must never be contacted",
        dedupe_key=f"blocked:{uuid.uuid4()}",
        recipient_role="Administrator",
    )
    notification.recipient_email = "buyer@real-client.example.com"
    db.flush()
    delivery_service.dispatch_pending(db, organization_id=org)
    assert notification.delivery_status == "dead_letter"
    assert "smtp_no_allowed_recipient" in (notification.delivery_error or "")
    assert smtp_sink.messages == []


def test_transport_failure_is_retried_then_dead_lettered(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "smtp_enabled", True)
    monkeypatch.setattr(settings, "smtp_host", "127.0.0.1")
    monkeypatch.setattr(settings, "smtp_port", 1)
    monkeypatch.setattr(settings, "smtp_max_attempts", 2)
    org = db.info["org1"].id
    notification, _ = notification_service.publish(
        db,
        organization_id=org,
        category="operations",
        severity="high",
        title="Transport failure",
        body="relay unavailable",
        dedupe_key=f"relay:{uuid.uuid4()}",
        recipient_role="Administrator",
    )
    notification.recipient_email = "ops@tradeflow.invalid"
    db.flush()
    delivery_service.dispatch_pending(db, organization_id=org)
    assert notification.delivery_status == "failed"
    assert notification.delivery_attempts == 1
    delivery_service.dispatch_pending(db, organization_id=org)
    assert notification.delivery_status == "dead_letter"
    assert notification.delivery_attempts == 2


def test_escalation_creates_critical_notification(client: TestClient, db: Session) -> None:
    settings = get_settings()
    org = db.info["org1"].id
    original, _ = notification_service.publish(
        db,
        organization_id=org,
        category="logistics",
        severity="high",
        title="Unacknowledged delay",
        body="no operator acknowledged the delay",
        dedupe_key=f"escalate:{uuid.uuid4()}",
        recipient_role="Administrator",
    )
    original.created_at = datetime.now(UTC) - timedelta(
        minutes=settings.notification_escalation_minutes + 5
    )
    db.flush()
    delivery_service.dispatch_pending(db, organization_id=org)
    escalation = db.query(Notification).filter_by(dedupe_key=f"escalation:{original.id}:1").one()
    assert escalation.severity == "critical"
    assert original.escalation_level == 1


def test_acknowledge_stops_escalation(client: TestClient, db: Session) -> None:
    org = db.info["org1"].id
    notification, _ = notification_service.publish(
        db,
        organization_id=org,
        category="logistics",
        severity="high",
        title="Acknowledged delay",
        body="operator acknowledged",
        dedupe_key=f"ack:{uuid.uuid4()}",
    )
    notification.created_at = datetime.now(UTC) - timedelta(hours=5)
    db.flush()
    notification_service.acknowledge(
        db,
        organization_id=org,
        notification_id=notification.id,
        actor_id=db.info["user1"].id,
    )
    delivery_service.dispatch_pending(db, organization_id=org)
    assert (
        db.query(Notification).filter_by(dedupe_key=f"escalation:{notification.id}:1").count() == 0
    )


def test_smtp_disabled_refuses_to_send(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "smtp_enabled", False)
    with pytest.raises(SmtpError) as excinfo:
        send_message(recipients=["ops@tradeflow.invalid"], subject="x", body="y")
    assert excinfo.value.code == "smtp_disabled"
    assert excinfo.value.retryable is False


def test_rules_are_seeded_once(client: TestClient, db: Session) -> None:
    org = db.info["org2"].id
    first = notification_service.ensure_default_rules(db, organization_id=org)
    second = notification_service.ensure_default_rules(db, organization_id=org)
    assert first and not second
    assert {rule.category for rule in first} >= {"integration", "logistics", "operations"}
