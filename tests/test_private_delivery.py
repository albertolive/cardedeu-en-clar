"""Loopback-only SMTP over real TLS; no third-party service or production credential."""

import base64
import hashlib
import json
import os
import socketserver
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import date
from email import policy
from email.parser import BytesParser
from pathlib import Path
from unittest.mock import patch

from pipeline import private_delivery as delivery

ROOT = Path(__file__).resolve().parents[1]


def fixture(d):
    (d / "redaccio").mkdir()
    evidence = json.dumps(
        {
            "town": "cardedeu",
            "month": "2026-12",
            "status": "incomplete",
            "documents": [{"title": "raw-only-secret", "telephone": "600 12 34 56"}],
        }
    ).encode()
    (d / "preview.html").write_bytes(b"<p>raw-only-secret</p>")
    (d / "evidence.json").write_bytes(evidence)
    checksum = hashlib.sha256(evidence).hexdigest()
    edition = json.dumps({"status": "private_draft", "dossier_sha256": checksum}).encode()
    html = b"<!doctype html><title>Private fixture</title><p>private-marker</p>"
    (d / "redaccio" / "edition.html").write_bytes(html)
    (d / "redaccio" / "edition.json").write_bytes(edition)
    (d / "redaccio" / "writer-status.json").write_text(
        json.dumps(
            {
                "status": "private_draft",
                "dossier_sha256": checksum,
                "edition_sha256": hashlib.sha256(edition).hexdigest(),
                "html_sha256": hashlib.sha256(html).hexdigest(),
            }
        )
    )
    (d / "redaccio" / "debug-secret.txt").write_text("never attach this")
    return html


class MailSink(socketserver.StreamRequestHandler):
    def handle(self):
        def reply(line):
            self.wfile.write((line + "\r\n").encode())

        reply("220 local")
        authed = False
        while raw := self.rfile.readline():
            line = raw.decode().strip()
            verb, _, rest = line.partition(" ")
            if verb.upper() == "EHLO":
                reply("250-local")
                reply("250 AUTH PLAIN")
            elif verb.upper() == "AUTH":
                authed = rest == "PLAIN " + base64.b64encode(b"\x00test\x00pass").decode()
                reply("235 ok" if authed else "535 authentication refused")
            elif not authed:
                reply("530 authenticate first")
            elif verb.upper() in ("MAIL", "RCPT"):
                self.server.envelope.append(line)
                reply("250 ok")
            elif verb.upper() == "DATA":
                reply("354 go")
                wire = bytearray()
                while (data := self.rfile.readline()) not in (b".\r\n", b""):
                    wire.extend(data[1:] if data.startswith(b"..") else data)
                self.server.messages.append(BytesParser(policy=policy.default).parsebytes(wire))
                reply("250 queued")
            elif verb.upper() == "QUIT":
                reply("221 bye")
                return
            else:
                reply("502 unsupported")


class DeliveryTests(unittest.TestCase):
    def cli(self, *args, env=None):
        return subprocess.run(
            [sys.executable, "-m", "pipeline.private_delivery", *map(str, args)],
            cwd=ROOT,
            check=False,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )

    def test_calendar_boundary_and_bad_month(self):
        self.assertEqual(delivery.resolve_month("cardedeu", today=date(2027, 1, 1)), "2026-12")
        self.assertNotEqual(self.cli("month", "cardedeu", "--month", "../../data").returncode, 0)
        self.assertNotEqual(self.cli("check-config", env={}).returncode, 0)

    def test_missing_changed_or_reused_dossier_stops_before_transport(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            fixture(d)
            self.assertEqual(self.cli("prepare", "cardedeu", "2026-12", d).returncode, 0)
            for name in ("redaccio/edition.html", "redaccio/edition.json", "evidence.json"):
                with self.subTest(name=name):
                    p = d / name
                    original = p.read_bytes()
                    p.write_bytes(original + b" ")
                    result = self.cli("prepare", "cardedeu", "2026-12", d)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn("private-marker", result.stderr)
                    p.write_bytes(original)
            (d / "redaccio" / "edition.html").unlink()
            self.assertNotEqual(self.cli("prepare", "cardedeu", "2026-12", d).returncode, 0)

    def test_writer_source_policy_exclusions_downgrade_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            fixture(d)
            evidence = d / "evidence.json"
            evidence.write_bytes(evidence.read_bytes().replace(b"incomplete", b"review_required"))
            edition = d / "redaccio" / "edition.json"
            status = d / "redaccio" / "writer-status.json"
            altered_edition = json.loads(edition.read_bytes())
            altered_status = json.loads(status.read_bytes())
            h = hashlib.sha256(evidence.read_bytes()).hexdigest()
            altered_edition["dossier_sha256"] = altered_status["dossier_sha256"] = h
            edition.write_text(json.dumps(altered_edition))
            altered_status["edition_sha256"] = hashlib.sha256(edition.read_bytes()).hexdigest()
            self.assertNotIn("excluded", altered_status)
            status.write_text(json.dumps(altered_status))
            self.assertEqual(delivery.package(d, "cardedeu", "2026-12")[2], "review_required")
            altered_status["excluded"] = {"unapproved_source": 1}
            status.write_text(json.dumps(altered_status))
            self.assertEqual(delivery.package(d, "cardedeu", "2026-12")[2], "incomplete")

    def test_actual_tls_authenticated_private_delivery(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            socketserver.TCPServer(("127.0.0.1", 0), MailSink) as server,
        ):
            d = Path(tmp)
            html = fixture(d)
            crt, key = d / "localhost.crt", d / "localhost.key"
            subprocess.run(
                [
                    "openssl",
                    "req",
                    "-x509",
                    "-newkey",
                    "rsa:2048",
                    "-nodes",
                    "-days",
                    "1",
                    "-keyout",
                    str(key),
                    "-out",
                    str(crt),
                    "-subj",
                    "/CN=localhost",
                    "-addext",
                    "subjectAltName=IP:127.0.0.1",
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(crt, key)
            server.socket = ctx.wrap_socket(server.socket, server_side=True)
            server.envelope, server.messages = [], []
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            env = dict(
                os.environ,
                SSL_CERT_FILE=str(crt),
                REVIEW_POLICY_APPROVED="yes",
                REVIEW_SMTP_HOST="127.0.0.1",
                REVIEW_SMTP_PORT=str(server.server_address[1]),
                REVIEW_SMTP_USER="test",
                REVIEW_SMTP_PASSWORD="pass",
                REVIEW_SMTP_FROM="from@example.test",
                REVIEW_SMTP_TO="reviewer@example.test",
            )
            try:
                preflight = self.cli("prepare", "cardedeu", "2026-12", d, env=env)
                self.assertEqual(preflight.returncode, 0)
                self.assertEqual(server.messages, [])
                result = self.cli("prepare", "cardedeu", "2026-12", d, "--send", env=env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("private-marker", result.stdout + result.stderr)
                self.assertIn("incomplete", result.stdout)
                self.assertEqual(len(server.messages), 1)
                msg = server.messages[0]
                self.assertEqual(str(msg["To"]), "reviewer@example.test")
                self.assertEqual(
                    server.envelope,
                    ["mail FROM:<from@example.test>", "rcpt TO:<reviewer@example.test>"],
                )
                read, manifest = list(msg.iter_attachments())
                self.assertEqual(read.get_payload(decode=True), html)
                self.assertEqual(manifest.get_content_type(), "application/json")
                meta = json.loads(manifest.get_payload(decode=True))
                self.assertEqual(
                    meta,
                    {
                        "town": "cardedeu",
                        "month": "2026-12",
                        "coverage": "incomplete",
                        "status": "private_draft",
                        "html_sha256": hashlib.sha256(html).hexdigest(),
                        "dossier_sha256": hashlib.sha256(
                            (d / "evidence.json").read_bytes()
                        ).hexdigest(),
                    },
                )
                for part in msg.walk():
                    raw = part.get_payload(decode=True) or b""
                    self.assertNotIn(b"raw-only-secret", raw)
                    self.assertNotIn(b"600 12 34 56", raw)
                blocked = self.cli(
                    "prepare",
                    "cardedeu",
                    "2026-12",
                    d,
                    "--send",
                    env=dict(env, REVIEW_POLICY_APPROVED=""),
                )
                self.assertNotEqual(blocked.returncode, 0)
                self.assertEqual(len(server.messages), 1)
                denied = self.cli(
                    "prepare",
                    "cardedeu",
                    "2026-12",
                    d,
                    "--send",
                    env=dict(env, REVIEW_SMTP_PASSWORD="wrong"),
                )
                self.assertNotEqual(denied.returncode, 0)
                self.assertNotIn("reviewer@", denied.stderr)
                self.assertEqual(len(server.messages), 1)
                many = self.cli(
                    "check-config", env=dict(env, REVIEW_SMTP_TO="one@a.test,two@a.test")
                )
                self.assertNotEqual(many.returncode, 0)
                failure = self.cli("failure", "cardedeu", "2026-12", env=env)
                self.assertEqual(failure.returncode, 0, failure.stderr)
                self.assertEqual(len(server.messages), 2)
                self.assertEqual(list(server.messages[1].iter_attachments()), [])
            finally:
                server.shutdown()
                worker.join(5)

    def test_approval_is_byte_exact_and_never_replaces_a_published_number(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "edicions").mkdir()
            item = json.loads((ROOT / "municipis/cardedeu/edicions/2026-12.json").read_bytes())
            item["pilot"] = False
            src = d / "approved.json"
            src.write_bytes(json.dumps(item).encode())
            digest = hashlib.sha256(src.read_bytes()).hexdigest()
            with patch.object(delivery, "town_dir", return_value=d):
                with self.assertRaises(delivery.ReviewError):
                    delivery.stage_reviewed("cardedeu", "2026-12", src, "wrong")
                delivery.stage_reviewed("cardedeu", "2026-12", src, digest)
                target = d / "edicions" / "2026-12.json"
                self.assertEqual(target.read_bytes(), src.read_bytes())
                with self.assertRaises(delivery.ReviewError):
                    delivery.stage_reviewed("cardedeu", "2026-12", src, digest)
                item["articles"][0]["private_notes"] = "never publish"
                src.write_bytes(json.dumps(item).encode())
                with self.assertRaises(delivery.ReviewError):
                    delivery.stage_reviewed(
                        "cardedeu", "2026-12", src, hashlib.sha256(src.read_bytes()).hexdigest()
                    )
