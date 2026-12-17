from datetime import UTC, datetime
from unittest import TestCase
from unittest.mock import patch
from zoneinfo import ZoneInfo

from pipeline.backup import snapshot
from pipeline.collect import article_html, collect, extract_pdf, feed, link, record
from pipeline.editor import Note, enrich, newsletter, report, reserve
from pipeline.store import ROOT, Local, migrate, town_dir

BASE = "https://vila.example/"
NOW = datetime(2026, 12, 17, 18, tzinfo=UTC)
RSS = b"""<rss xmlns:atom="http://www.w3.org/2005/Atom"><channel>
<atom:link rel="next" href="https, https://vila.example/rss?page=2"/>
<item><link>https, https://vila.example/ple</link>
<pubDate>Wed, 16 Dec 2026 23:30:00 +0000</pubDate></item></channel></rss>"""
HTML = b'<main><h1>Ple</h1><p>El ple es reuneix el dia 22 de desembre.</p><a href="/pressupost.pdf">PDF</a></main>'
cfg = {"feeds": [{"kind": "rss", "url": BASE + "rss"}], "timezone": "Europe/Madrid", "manual": []}


class PipelineTests(TestCase):
    def setUp(self):
        self.db = Local(":memory:")
        migrate(self.db)
        migrate(self.db)
        self.files = {
            BASE + "rss": RSS,
            BASE + "rss?page=2": RSS.replace(b'rel="next"', b'rel="previous"')
            .replace(b"/ple", b"/vell")
            .replace(b"Dec", b"Sep"),
            BASE + "ple": HTML,
            BASE + "pressupost.pdf": b"fake",
        }

    def tearDown(self):
        self.db.close()

    def run_collect(self, town="cardedeu"):
        return collect(self.db, town, self.files.__getitem__, settings=cfg, now=NOW)

    def test_feed_and_domain(self):
        rows, nxt = feed(RSS, BASE, ZoneInfo("Europe/Madrid"))
        self.assertEqual(rows, [(BASE + "ple", "2026-12-17")])
        self.assertEqual(nxt, BASE + "rss?page=2")
        for u in ["http://vila.example", "//other.example", "https://user@vila.example"]:
            with self.assertRaises(ValueError):
                link(BASE, u)
        with self.assertRaises(ValueError):
            town_dir("../secret")
        with self.assertRaises(ValueError):
            article_html(b"<script></script>", BASE)

    def test_deduplication_changed_pdf_and_town_isolation(self):
        with patch("pipeline.collect.extract_pdf", return_value="pressupost inicial") as pdf:
            self.assertEqual(self.run_collect()["changes"], 2)
            self.assertEqual(self.run_collect()["changes"], 0)
            self.assertEqual(self.run_collect("altra-vila")["changes"], 2)
            pdf.return_value = "pressupost esmenat"
            self.assertEqual(self.run_collect()["changes"], 1)
            pdf.return_value = "pressupost inicial"
            self.assertEqual(self.run_collect()["changes"], 1)
        self.assertEqual(len(self.db.execute("SELECT * FROM versions WHERE town='cardedeu'")), 4)
        self.assertIn("Versió 3", report(self.db, "cardedeu", "2026-12"))
        self.assertNotIn("altra-vila", report(self.db, "cardedeu", "2026-12"))

    def test_report_and_recovery(self):
        with patch("pipeline.collect.extract_pdf", side_effect=ValueError("bad pdf")):
            self.assertIn(BASE + "pressupost.pdf", self.run_collect()["errors"])
        with patch("pipeline.collect.extract_pdf", return_value="correcte"):
            self.assertEqual(self.run_collect()["changes"], 1)
        self.assertFalse(self.db.execute("SELECT * FROM checks WHERE error IS NOT NULL"))

    def test_real_pdf(self):
        data = extract_pdf((ROOT / "public/pdf/cardedeu-2026-12.pdf").read_bytes())
        self.assertIn("[p. 3]", data)
        self.assertIn("Serreta", data)
        with self.assertRaises(ValueError):
            extract_pdf(b"not PDF")

    def test_no_out_of_window(self):
        record(
            self.db,
            "cardedeu",
            BASE,
            "Municipi",
            "Sessió extraordinària del ple",
            None,
            "2026-11-30T23:30:00+00:00",
        )
        self.assertIn("extraordinària", report(self.db, "cardedeu", "2026-12"))
        self.assertNotIn("extraordinària", report(self.db, "cardedeu", "2026-11"))

    def test_ai_quotes_budget_and_cache(self):
        day = "2026-02-01"
        self.assertEqual(sum(reserve(self.db, day) for _ in range(12)), 8)
        row = "Exemple de document públic"
        record(self.db, "cardedeu", BASE, "Document", row, None, NOW.isoformat())

        def note(text):
            return Note(
                title="Títol", summary="Resum provisional", evidence=text, verify="Verifica"
            )

        with self.assertRaises(ValueError):
            enrich(self.db, "cardedeu", lambda _: note("cita falsa que no hi és"))
        self.assertIn("Nota descartada", report(self.db, "cardedeu", "2026-12"))
        self.db.execute("DELETE FROM rejected_notes")
        self.assertEqual(enrich(self.db, "cardedeu", lambda _: note(row)), 1)
        self.assertEqual(enrich(self.db, "cardedeu", lambda _: note(row)), 0)
        self.assertIn("Resum provisional", report(self.db, "cardedeu", "2026-12"))

    def test_full_archive_restored(self):
        target = Local(":memory:")
        try:
            for n in range(55):
                record(
                    self.db, "cardedeu", BASE + str(n), "Document", str(n), None, NOW.isoformat()
                )
            self.assertEqual(snapshot(self.db, target)["versions"], 55)
            self.assertEqual(
                report(self.db, "cardedeu", "2026-12"), report(target, "cardedeu", "2026-12")
            )
        finally:
            target.close()

    def test_mail_is_an_export(self):
        html = newsletter("cardedeu", "2026-12", "https://example.org")
        self.assertIn("https://example.org/cardedeu/articles/2026-12/serreta/", html)
        self.assertNotIn("AI_TOKEN", html)
        with self.assertRaises(ValueError):
            newsletter("cardedeu", "2026-12", "javascript:alert()")
