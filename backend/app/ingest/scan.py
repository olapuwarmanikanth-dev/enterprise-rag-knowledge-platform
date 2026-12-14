"""Malware scan hook (docs/security.md T5).

``none`` (default) records ``scan_status = skipped``: nothing is scanned and the UI says so.
``clamd`` streams the bytes to a ClamAV daemon with the INSTREAM command. It is not part of CI.
"""

from __future__ import annotations

import socket
import struct

from app.core.config import get_settings


class InfectedFile(Exception):
    """The scanner reported a signature match. The message names the signature."""


class ScannerUnavailable(Exception):
    """The configured scanner could not be reached (transient; the job is retried)."""


def scan(data: bytes) -> str:
    """Return the scan status to store: ``clean`` or ``skipped``. Raises on a finding."""
    s = get_settings()
    if s.malware_scanner == "none":
        return "skipped"
    return _clamd_instream(data, s.clamd_host, s.clamd_port)


def _clamd_instream(data: bytes, host: str, port: int, chunk: int = 65536) -> str:
    try:
        with socket.create_connection((host, port), timeout=30) as sock:
            sock.sendall(b"zINSTREAM\0")
            for i in range(0, len(data), chunk):
                part = data[i : i + chunk]
                sock.sendall(struct.pack("!L", len(part)) + part)
            sock.sendall(struct.pack("!L", 0))
            reply = sock.recv(4096).decode("utf-8", "replace").strip("\0").strip()
    except OSError as exc:
        raise ScannerUnavailable("malware scanner unavailable") from exc
    if reply.endswith("OK"):
        return "clean"
    if reply.endswith("FOUND"):
        raise InfectedFile(reply.split(":", 1)[-1].replace("FOUND", "").strip())
    raise ScannerUnavailable(f"unexpected scanner reply: {reply[:80]}")
