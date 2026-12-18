from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from pipeline.evidence import (
    CitedText,
    OcrBudget,
    Passage,
    SuggestedClaims,
    build_preview,
    collect_evidence,
    inventory,
    merge_history_evidence,
    official_url,
    private_directory,
    private_write,
    published_html,
    read_pdf,
    render_preview,
    search_url,
    selected_passages,
    suggest_dossiers,
    verified_claims,
)

NOW = "2027-01-01T10:00:00+00:00"
MONTH = "2026-12"
OFFICIAL = "https://www.cardedeu.cat"
SEED = OFFICIAL + "/actualitat/mostra/avisa/"
HISTORY = OFFICIAL + "/actualitat/mostra/acord/"
DISTRACTOR = OFFICIAL + "/actualitat/mostra/veina/"
PDF = OFFICIAL + "/media/annex.pdf"


def page(title, day, body):
    return (
        "<!doctype html><meta charset='utf-8'>"
        f"<meta property='article:published_time' content='{day}'>"
        f"<main><h1>{title}</h1>{body}</main>"
    ).encode()


class EvidenceTests(unittest.TestCase):
    def test_unknown_dossier_with_history_excludes_same_area(self):
        new = page(
            "L’observatori del torrent obre",
            "2026-12-30",
            "<p>L’observatori del torrent entra en servei al barri el 18 de gener de 2027.</p>",
        )
        old = page(
            "Acord sobre l’observatori del torrent",
            "2024-07-26",
            "<p>El Ple va aprovar crear l’observatori del torrent el 25 de juliol de 2024.</p>",
        )
        other = page(
            "Un nou mirador al barri",
            "2026-12-29",
            "<p>Al mateix barri el Ple impulsa el mirador del vell camí amb una finalitat distinta.</p>",
        )
        index = (
            f"<a href='{HISTORY}'><span class='title'>Acord anterior</span></a>"
            f"<a href='{DISTRACTOR}'><span class='title'>Projecte veí</span></a>"
        ).encode()
        query = "observatori del torrent"
        paths = {SEED: new, HISTORY: old, DISTRACTOR: other, search_url(query): index}
        docs, passages, covered = collect_evidence(
            {"name": "Cardedeu"},
            MONTH,
            paths.__getitem__,
            seeds=[SEED],
            dossiers=[query],
            captured_at=NOW,
        )
        result, missing = selected_passages(passages, [query], MONTH)
        self.assertEqual(len(docs), 3)
        self.assertEqual({p.url for p in result}, {SEED, HISTORY})
        self.assertEqual({p.published for p in result}, {"2026-12-30", "2024-07-26"})
        self.assertEqual({p.captured_at for p in result}, {NOW})
        self.assertFalse(covered)
        self.assertFalse(missing)

    def test_dynamic_alias_needs_no_code_edit(self):
        docs = [
            {"title": "Nou observatori del torrent", "published": "2026-12-09"},
            {"title": "Acord observatori del torrent primer", "published": "2026-12-18"},
            {"title": "L’altre mirador local", "published": "2026-12-19"},
        ]
        self.assertIn("observatori del torrent", suggest_dossiers(docs, MONTH))
        self.assertFalse(suggest_dossiers(docs, "2026-09"))

    def test_month_wide_does_not_hide_unrelated_one_off_or_budget_omissions(self):
        same = Passage(
            SEED,
            "Observatori del torrent",
            NOW,
            "a" * 64,
            "L’observatori del torrent rep una nova aprovació.",
            published="2026-12-17",
        )
        one_off = Passage(
            DISTRACTOR,
            "Reobertura d’un pont",
            NOW,
            "b" * 64,
            "El pont resta obert després de l’actuació.",
            published="2026-12-16",
        )
        values = [same, one_off]
        results, _ = selected_passages(
            values, ["observatori del torrent"], MONTH, include_month=True
        )
        self.assertEqual({p.url for p in results}, {SEED, DISTRACTOR})
        gaps = []
        budgeted, _ = selected_passages(
            values,
            ["observatori del torrent"],
            MONTH,
            include_month=True,
            max_monthly_documents=1,
            coverage=gaps,
        )
        self.assertEqual(gaps, [{"issue": "monthly_editorial_budget", "remaining": 1}])
        self.assertEqual({p.url for p in budgeted}, {SEED})

    def test_ledger_excerpt_for_broken_source_is_not_sent_as_evidence(self):
        snapshot = {
            "url": SEED,
            "published": "2026-12-16",
            "parent": None,
            "seen": NOW,
            "title": "Original",
            "digest": "a" * 64,
            "excerpt": "Snippet of old file.",
        }

        def broken(_):
            raise OSError("Unreachable")

        docs, passages, covered = collect_evidence(
            {"name": "Cardedeu", "timezone": "Europe/Madrid", "feeds": []},
            MONTH,
            broken,
            snapshots=[snapshot],
        )
        self.assertFalse(docs)
        self.assertFalse(passages)
        self.assertIn({"url": SEED, "issue": "ledger_excerpt_not_full_source"}, covered)

    def test_date_disagreement_with_daily_ledger_is_not_promoted_to_fact(self):
        older = {
            "url": SEED,
            "published": "2026-12-15",
            "parent": None,
            "seen": NOW,
            "title": "Original",
            "digest": "a" * 64,
            "excerpt": "Daily snapshot",
        }
        latest = {**older, "published": "2026-12-28"}
        live = page(
            "Acord sobre el torrent",
            "2026-12-29",
            "<p>Una data nova qüestiona les metadades de l’inventari.</p>",
        )
        docs, passages, covered = collect_evidence(
            {"name": "Cardedeu", "timezone": "Europe/Madrid", "feeds": []},
            MONTH,
            {SEED: live}.__getitem__,
            snapshots=[latest, older],
        )
        self.assertIsNone(docs[0]["published"])
        self.assertIsNone(passages[0].published)
        self.assertEqual(docs[0]["effective_url"], SEED)
        self.assertIn(
            {
                "url": SEED,
                "issue": "publication_date_conflict",
                "inventory_date": "2026-12-28",
                "source_date": "2026-12-29",
            },
            covered,
        )

    def test_inventory_uses_publication_date_even_if_discovered_next_month(self):
        class Reader:
            def __init__(self):
                self.db = sqlite3.connect(":memory:")
                self.db.row_factory = sqlite3.Row
                self.db.executescript(
                    "CREATE TABLE versions (town, url, published, seen, digest, title, parent, "
                    "excerpt, revision); "
                    "INSERT INTO versions VALUES "
                    "('cardedeu','late','2026-12-30','2027-01-01','h','late',null,'text',1),"
                    "('cardedeu','old','2026-11-30','2026-12-01','h','old',null,'text',1),"
                    "('cardedeu','unknown',NULL,'2026-12-31','h','unknown',null,'text',1),"
                    "('cardedeu','old-unknown',NULL,'2026-11-20','h','older',null,'text',1),"
                    "('cardedeu','old-unknown',NULL,'2026-12-15','h','changed',null,'text',2),"
                    "('cardedeu','late','2026-12-15','2027-01-02','h','corrected',null,'text',2);"
                )

            def execute(self, query, *params):
                return [dict(row) for row in self.db.execute(query, params)]

        db = Reader()
        try:
            rows, too_many = inventory(db, "cardedeu", MONTH)
            self.assertEqual({x["url"] for x in rows}, {"late", "unknown"})
            self.assertFalse(too_many)
            self.assertEqual(
                next(row for row in rows if row["url"] == "late")["title"], "corrected"
            )
        finally:
            db.db.close()

    def test_date_never_promoted_from_update_or_retrieval_date(self):
        self.assertIsNone(
            published_html(
                '<main><span class="date">Darrera actualització: 18.12.2026</span></main>'.encode()
            )
        )
        self.assertEqual(published_html(page("Title", "2026-12-31", "<p>Text</p>")), "2026-12-31")

    def test_deadline_is_not_an_implicit_publication_date(self):
        raw = (
            b'<main><time datetime="2027-01-12">Termini</time>'
            b'<time itemprop="datePublished" datetime="2026-12-30">Publicat</time></main>'
        )
        self.assertEqual(published_html(raw), "2026-12-30")
        self.assertIsNone(
            published_html(b'<main><time datetime="2027-01-12">Termini</time></main>')
        )

    def test_global_ocr_budget_applies_across_documents(self):
        native = ("text only available after OCR " * 7).encode()
        budget = OcrBudget(pages_remaining=1)

        def runner(cmd, **_kwargs):
            return CompletedProcess(cmd, 0, stdout=native if cmd[0] == "tesseract" else b"")

        first = list(read_pdf(b"%PDF-1.6", runner=runner, budget=budget))
        second = list(read_pdf(b"%PDF-1.6", runner=runner, budget=budget))
        self.assertEqual(first[0][2], "ocr")
        self.assertEqual(second, [(1, "", "ocr_budget")])

    def test_existing_private_directory_is_tightened(self):
        with tempfile.TemporaryDirectory() as work:
            scratch = Path(work)
            dst = scratch / "private/cardedeu"
            dst.mkdir(mode=0o755, parents=True)
            with patch("pipeline.evidence.VAR", scratch):
                self.assertEqual(private_directory(dst), dst)
                self.assertEqual(dst.stat().st_mode & 0o777, 0o700)

    def test_additional_pdf_pages_are_reported_if_not_selected(self):
        first = Passage(PDF, "Article", NOW, "a" * 64, "First page", 1, "2026-12-17", "native")
        last = Passage(PDF, "Article", NOW, "a" * 64, "Later page", 40, "2026-12-17", "native")
        coverage = []
        selected, _ = selected_passages([first, last], [], MONTH, coverage=coverage)
        self.assertEqual(selected, [first])
        self.assertEqual(coverage, [{"url": PDF, "pages": [40], "issue": "pdf_pages_not_selected"}])

    def test_pdf_ocr_passes_twenty_and_reports_technical_gaps(self):
        native = ("text from the native layer " * 7).encode()
        output = native + b"\f" * 22
        calls = []

        def runner(cmd, **_kwargs):
            calls.append(cmd)
            if cmd[0] == "pdftotext":
                return CompletedProcess(cmd, 0, stdout=output)
            if cmd[0] == "tesseract":
                return CompletedProcess(cmd, 0, stdout=native)
            return CompletedProcess(cmd, 0, stdout=b"")

        pages = list(read_pdf(b"%PDF-1.6", runner=runner, max_pages=21))
        self.assertEqual(pages[0][2], "native")
        self.assertEqual(pages[20][2], "ocr")
        self.assertEqual(pages[21][2], "page_limit")
        self.assertTrue(any("21" in cmd for cmd in calls if cmd[0] == "pdftoppm"))
        self.assertNotEqual(pages[0][1], "")
        self.assertEqual(list(read_pdf(b"%PDF-1.6", runner=runner, ocr=False))[20][2], "needs_ocr")

    def test_scope_limits_are_visible_without_reporting_a_regression(self):
        scope = [{"url": SEED, "issue": "not_auto_discovered"}]
        report = build_preview("cardedeu", MONTH, [], [], scope, captured_at=NOW)
        self.assertEqual(report["status"], "review_required")
        self.assertIn("Límit d’abast", render_preview(report))
        report = build_preview(
            "cardedeu",
            MONTH,
            [],
            [],
            [*scope, {"url": SEED, "issue": "ocr_failed"}],
            captured_at=NOW,
        )
        self.assertEqual(report["status"], "incomplete")
        self.assertIn("Incidència", render_preview(report))

    def test_shared_pdf_keeps_primary_capture_and_does_not_duplicate_citations(self):
        primary = {"url": PDF, "published": "2026-12-17", "sha256": "a" * 64}
        historical = {**primary, "published": "2026-10-17", "sha256": "b" * 64}
        new = Passage(
            PDF,
            "PDF",
            NOW,
            primary["sha256"],
            "Source, current page",
            4,
            primary["published"],
            "native",
        )
        old = Passage(
            PDF,
            "PDF",
            NOW,
            historical["sha256"],
            "Source, older page",
            4,
            historical["published"],
            "native",
        )
        docs, quotes = merge_history_evidence([primary], [new], [historical], [old])
        self.assertEqual(docs, [primary])
        self.assertEqual(quotes, [new])

    def test_quote_checks_exact_pdf_page_and_unverified_number(self):
        p = Passage(
            PDF,
            "Acord",
            NOW,
            "a" * 64,
            "El text signat indica una aprovació inicial.",
            24,
            "2026-12-17",
            "native",
        )
        other = Passage(
            PDF,
            "Acord",
            NOW,
            "a" * 64,
            "Una altra pàgina conté el títol de l’ordenança.",
            7,
            "2026-12-17",
            "native",
        )
        payload = SuggestedClaims(
            claims=[
                CitedText(text="L’acord és una aprovació inicial.", evidence_id=p.id, quote=p.text),
                CitedText(text="El ple n’ha aprovat una.", evidence_id=other.id, quote=p.text),
                CitedText(text="L’acord indica la data 23.", evidence_id=p.id, quote=p.text),
            ]
        )
        accepted, gaps = verified_claims(payload, [p, other])
        self.assertEqual(len(accepted), 1)
        self.assertEqual(accepted[0]["citation"], PDF + "#page=24")
        self.assertEqual(accepted[0]["review"], "provenance_only")
        self.assertEqual([x["issue"] for x in gaps], ["unmatched_quote", "unsupported_numbers"])
        data = build_preview(
            "cardedeu", MONTH, [], [p, other], [], captured_at=NOW, suggested=payload
        )
        rendered = render_preview(data)
        self.assertIn("Esborrany privat", rendered)
        self.assertIn("#page=24", rendered)
        self.assertNotIn("L’acord indica la data 23.", rendered)

    def test_private_guard(self):
        with self.assertRaises(ValueError):
            official_url("https://www.cardedeu.cat.attacker.invalid/arxiu.pdf")
        with self.assertRaises(ValueError):
            private_directory(Path("public/dossier"))
        with tempfile.TemporaryDirectory() as work:
            target = Path(work) / "preview.html"
            private_write(target, "only me")
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            self.assertEqual(target.read_text(), "only me")


if __name__ == "__main__":
    unittest.main()
