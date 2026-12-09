"""Local SMTP sink simulator for notification delivery verification.

Plain-text SMTP server implemented with the standard library only. Messages are written to
a JSONL spool under ``SMTP_SINK_DIR`` so delivery can be inspected without external mail.
Synthetic recipients only; this simulator must never be pointed at real addresses.
"""

import asyncio
import json
import os
import pathlib
import time
import uuid

HOST = os.environ.get("SMTP_SINK_HOST", "0.0.0.0")
PORT = int(os.environ.get("SMTP_SINK_PORT", "2525"))
SPOOL = pathlib.Path(os.environ.get("SMTP_SINK_DIR", "/var/lib/tradeflow/smtp-spool"))


class Session:
    """Single SMTP conversation state."""

    def __init__(self) -> None:
        self.sender = ""
        self.recipients: list[str] = []
        self.data = False
        self.buffer: list[str] = []


def _record(session: Session, payload: str) -> str:
    SPOOL.mkdir(parents=True, exist_ok=True)
    message_id = uuid.uuid4().hex
    headers: dict[str, str] = {}
    for line in payload.splitlines():
        if not line.strip():
            break
        if ":" in line:
            key, value = line.split(":", 1)
            headers[key.strip().lower()] = value.strip()
    record = {
        "id": message_id,
        "received_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "sender": session.sender,
        "recipients": list(session.recipients),
        "subject": headers.get("subject", ""),
        "message": payload,
    }
    with (SPOOL / "messages.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")
    return message_id


async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    session = Session()

    async def send(line: str) -> None:
        writer.write((line + "\r\n").encode())
        await writer.drain()

    await send("220 tradeflow-smtp-sink ESMTP ready")
    try:
        while True:
            raw = await reader.readline()
            if not raw:
                break
            line = raw.decode(errors="replace").rstrip("\r\n")
            verb = line.split(" ", 1)[0].upper()
            if session.data:
                if line == ".":
                    session.data = False
                    message_id = _record(session, "\n".join(session.buffer))
                    session.buffer.clear()
                    await send(f"250 2.0.0 queued as {message_id}")
                else:
                    session.buffer.append(line[1:] if line.startswith("..") else line)
                continue
            if verb in {"EHLO", "HELO"}:
                await send("250-tradeflow-smtp-sink")
                await send("250-8BITMIME")
                await send("250 OK")
            elif verb == "MAIL":
                session.sender = line.split(":", 1)[-1].strip().strip("<>")
                await send("250 2.1.0 Sender OK")
            elif verb == "RCPT":
                recipient = line.split(":", 1)[-1].strip().strip("<>")
                if "@" not in recipient:
                    await send("550 5.1.3 Bad recipient address")
                    continue
                session.recipients.append(recipient)
                await send("250 2.1.5 Recipient OK")
            elif verb == "DATA":
                session.data = True
                await send("354 End data with <CR><LF>.<CR><LF>")
            elif verb == "RSET":
                session.__init__()
                await send("250 2.0.0 Reset")
            elif verb == "NOOP":
                await send("250 2.0.0 OK")
            elif verb == "QUIT":
                await send("221 2.0.0 Bye")
                break
            else:
                await send("502 5.5.2 Command not implemented")
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except ConnectionError:
            pass


async def main() -> None:
    server = await asyncio.start_server(handle, HOST, PORT)
    print(f"smtp-sink listening on {HOST}:{PORT} spool={SPOOL}", flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
