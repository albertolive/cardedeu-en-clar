"""Loopback-only SMTP over real TLS; no third-party service or production credential."""

import base64
import hashlib
import io
import json
import os
import socketserver
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import contextmanager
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
                    [
                        line.partition(":")[0].lower() + ":" + line.partition(":")[2]
                        for line in server.envelope
                    ],
                    ["mail from:<from@example.test>", "rcpt to:<reviewer@example.test>"],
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

    def test_public_gate_rejects_duplicate_members_and_invalid_complete_schema(self):
        valid = json.loads((ROOT / "municipis/cardedeu/edicions/2026-12.json").read_bytes())
        valid["number"], valid["pilot"] = "01", False
        raw = json.dumps(valid, ensure_ascii=False)
        duplicate_top = raw.replace('"title": ', '"title": "raw-only-secret", "title": ', 1)
        duplicate_source = raw.replace('"url": ', '"url": "https://secret.test/", "url": ', 1)
        invalid = []
        for field in ("slug", "summary", "topic", "section", "follow", "art", "paragraphs"):
            candidate = json.loads(raw)
            del candidate["articles"][0][field]
            invalid.append(json.dumps(candidate))
        for url in ("http://example.test", "https://", "file:///tmp/private"):
            candidate = json.loads(raw)
            candidate["articles"][0]["sources"][0]["url"] = url
            invalid.append(json.dumps(candidate))
        for field, value in (
            ("pilot", 0),
            ("number", " "),
            ("pdf", "file:///private.pdf"),
            ("date", "2026-12-32"),
            ("date", "2027-01-01"),
        ):
            candidate = json.loads(raw)
            candidate[field] = value
            invalid.append(json.dumps(candidate))
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "edicions").mkdir()
            src = d / "approved.json"
            with patch.object(delivery, "town_dir", return_value=d):
                variants = [s.encode() for s in [duplicate_top, duplicate_source, *invalid]]
                variants.extend((raw.encode("utf-16"), raw.encode("utf-8-sig")))
                for approved in variants:
                    src.write_bytes(approved)
                    with self.assertRaises(delivery.ReviewError):
                        delivery.stage_reviewed(
                            "cardedeu", "2026-12", src, hashlib.sha256(approved).hexdigest()
                        )
                    self.assertFalse((d / "edicions/2026-12.json").exists())

    def test_staging_waits_for_complete_write_and_never_clobbers_a_racing_pilot(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "edicions").mkdir()
            pilot = (ROOT / "municipis/cardedeu/edicions/2026-12.json").read_bytes()
            issue = json.loads(pilot)
            issue["pilot"], issue["number"] = False, "01"
            raw = json.dumps(issue).encode()
            source = d / "approved.json"
            source.write_bytes(raw)
            target = d / "edicions/2026-12.json"
            digest = hashlib.sha256(raw).hexdigest()
            real_temp = tempfile.NamedTemporaryFile
            real_link = os.link

            @contextmanager
            def partly_written(*args, **kwargs):
                with real_temp(*args, **kwargs) as out:

                    class FailingOutput:
                        name = out.name

                        def write(self, data):
                            out.write(data[:12])
                            out.flush()
                            if target.exists():
                                raise AssertionError("A partial edition was made visible")
                            raise OSError("synthetic disk failure")

                    yield FailingOutput()

            with patch.object(delivery, "town_dir", return_value=d):
                with (
                    patch.object(delivery.tempfile, "NamedTemporaryFile", partly_written),
                    self.assertRaisesRegex(OSError, "synthetic disk failure"),
                ):
                    delivery.stage_reviewed("cardedeu", "2026-12", source, digest)
                self.assertEqual(list(target.parent.iterdir()), [])

                def racing_link(temp, destination):
                    self.assertFalse(destination.exists())
                    self.assertEqual(Path(temp).read_bytes(), raw)
                    destination.write_bytes(pilot)
                    return real_link(temp, destination)

                with (
                    patch.object(delivery.os, "link", side_effect=racing_link),
                    self.assertRaises(delivery.ReviewError),
                ):
                    delivery.stage_reviewed("cardedeu", "2026-12", source, digest)
                self.assertEqual(target.read_bytes(), pilot)
                self.assertEqual(list(target.parent.iterdir()), [target])

    def test_staged_file_stays_successful_if_only_private_temp_cleanup_fails(self):
        issue = json.loads((ROOT / "municipis/cardedeu/edicions/2026-12.json").read_bytes())
        issue["pilot"], issue["number"] = False, "01"
        raw = json.dumps(issue).encode()
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "edicions").mkdir()
            source = d / "approved.json"
            source.write_bytes(raw)
            target = d / "edicions/2026-12.json"

            def reject_cleanup(path, **kw):
                self.assertTrue(path.name.startswith(".approved-"))
                self.assertEqual(path.suffix, ".tmp")
                self.assertFalse(path.stat().st_mode & 0o077)
                raise OSError("test cleanup failure")

            with (
                patch.object(delivery, "town_dir", return_value=d),
                patch.object(Path, "unlink", autospec=True, side_effect=reject_cleanup),
                patch("sys.stderr", new_callable=io.StringIO) as error,
            ):
                delivery.stage_reviewed(
                    "cardedeu", "2026-12", source, hashlib.sha256(raw).hexdigest()
                )
            self.assertEqual(target.read_bytes(), raw)
            self.assertFalse(target.stat().st_mode & 0o077)
            self.assertIn("temporal", error.getvalue())
            self.assertNotIn(str(d), error.getvalue())
            self.assertNotIn("test cleanup failure", error.getvalue())

            with (
                patch.object(delivery, "town_dir", return_value=d),
                patch.object(Path, "unlink", autospec=True, side_effect=reject_cleanup),
                patch("sys.stderr") as unavailable,
            ):
                unavailable.write.side_effect = BrokenPipeError("test stderr unavailable")
                os.unlink(target)
                delivery.stage_reviewed(
                    "cardedeu", "2026-12", source, hashlib.sha256(raw).hexdigest()
                )
                self.assertEqual(target.read_bytes(), raw)

                os.unlink(target)
                with (
                    patch.object(delivery.os, "link", side_effect=OSError("test original failure")),
                    self.assertRaisesRegex(OSError, "test original failure"),
                ):
                    delivery.stage_reviewed(
                        "cardedeu", "2026-12", source, hashlib.sha256(raw).hexdigest()
                    )
                self.assertFalse(target.exists())

    def test_approval_is_byte_exact_and_never_replaces_a_published_number(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "edicions").mkdir()
            item = json.loads((ROOT / "municipis/cardedeu/edicions/2026-12.json").read_bytes())
            item["pilot"] = False
            item["number"] = "01"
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
