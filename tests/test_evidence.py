from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace
from unittest.mock import patch

from pipeline.evidence import (
    CitedText,
    OcrBudget,
    Passage,
    SuggestedClaims,
    build_preview,
    collect_evidence,
    collect_history,
    inventory,
    main,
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
    def test_privacy_coverage_is_aggregated_without_text_or_location(self):
        omitted_html = OFFICIAL + "/actualitat/private-path-marker"
        omitted_pdf = OFFICIAL + "/media/private-pdf-marker.pdf"
        private = "Llista provisional de persones admeses: PRIVATE-BODY-MARKER."
        texts = {
            omitted_html: page(private, "2026-12-19", "<p>Una dada que no es publica.</p>"),
            SEED: page(
                "Avís municipal",
                "2026-12-20",
                f"<p>{private}</p><p>El centre està obert al públic aquest mes.</p>",
            ),
            PDF: b"%PDF-1.6 mixed-public-and-private",
            omitted_pdf: b"%PDF-1.6 entirely-private",
        }

        def pdf_pages(raw, **_):
            if raw == texts[PDF]:
                return [
                    (1, "Informació pública contrastada del centre.", "native"),
                    (2, private, "native"),
                    (3, "", "unreadable"),
                ]
            return [(1, private, "native"), (2, "", "unreadable")]

        with patch("pipeline.evidence.read_pdf", side_effect=pdf_pages):
            docs, passages, covered = collect_evidence(
                {"name": "Cardedeu"}, MONTH, texts.__getitem__, seeds=list(texts), captured_at=NOW
            )
        self.assertEqual({d["url"] for d in docs}, {SEED, PDF})
        self.assertEqual({(p.url, p.page) for p in passages}, {(SEED, None), (PDF, 1)})
        self.assertEqual(
            [x for x in covered if x["issue"].startswith("privacy_")],
            [
                {"issue": "privacy_excluded_block", "count": 1},
                {"issue": "privacy_excluded_document", "count": 1},
                {"issue": "privacy_excluded_page", "count": 2},
            ],
        )
        self.assertEqual(
            [x for x in covered if x["issue"] == "unreadable"],
            [{"url": PDF, "page": 3, "issue": "unreadable"}],
        )
        preview = build_preview("cardedeu", MONTH, docs, passages, covered, captured_at=NOW)
        self.assertEqual(preview["status"], "incomplete")
        for rendered in (str(preview), render_preview(preview)):
            self.assertNotIn("PRIVATE-BODY-MARKER", rendered)
            self.assertNotIn("private-path-marker", rendered)
            self.assertNotIn("private-pdf-marker", rendered)

    def test_history_cannot_restore_excluded_urls_or_recount_known_annexes(self):
        day = "2026-12-19"
        private = "Llista provisional de persones admeses: PRIVATE-SOURCE-MARKER"
        hidden_pdf = OFFICIAL + "/media/private-requested-mark.pdf"
        redirect = OFFICIAL + "/media/private-effective-mark.pdf"
        alias = OFFICIAL + "/media/private-alternate-mark.pdf"
        hidden_parent = OFFICIAL + "/actualitat/private-with-annexes"
        unvisited_annex = OFFICIAL + "/media/private-unvisited-annex.pdf"
        docket = "servei municipal del barri"
        replies = {
            SEED: page(
                "Avís inicial",
                day,
                f"<p>La informació pública del nou servei municipal ja està disponible.</p>"
                f'<a href="{PDF}">Annex públic</a>',
            ),
            PDF: b"%PDF-1.6 part public",
            hidden_pdf: b"%PDF-1.6 withheld by label",
            alias: b"%PDF-1.6 withheld by label",
            hidden_parent: page(private, day, f'<a href="{unvisited_annex}">Annex</a>'),
            HISTORY: page(
                "Acord anterior",
                "2024-06-02",
                f'<a href="{PDF}">Annex públic</a><a href="{hidden_pdf}">Annex vist</a>'
                f'<a href="{alias}">Annex a través de la redirecció</a>',
            ),
            search_url(
                docket
            ): f'<a href="{HISTORY}"><span class="title">Acord</span></a>'.encode(),
        }
        seen = []

        def fetch(url):
            seen.append(url)
            return replies[url]

        fetch.effective_urls = {hidden_pdf: redirect, alias: redirect}
        snapshots = [
            {"url": url, "published": day, "title": title, "seen": NOW, "digest": "1"}
            for url, title in (
                (SEED, "Avís inicial"),
                (hidden_pdf, private),
                (hidden_parent, private),
            )
        ]
        config = {"name": "Cardedeu", "timezone": "Europe/Madrid", "feeds": []}
        blocked = set()
        budget = OcrBudget()
        paragraphs = [
            (1, "Informació pública contrastada del centre durant el desembre.", "native"),
            (2, private, "native"),
        ]
        with patch("pipeline.evidence.read_pdf", return_value=paragraphs) as read:
            docs, parts, coverage = collect_evidence(
                config,
                MONTH,
                fetch,
                snapshots=snapshots,
                excluded_urls=blocked,
                ocr_budget=budget,
                captured_at=NOW,
            )
            later_docs, later_parts, later_coverage = collect_history(
                config,
                MONTH,
                fetch,
                [docket],
                NOW,
                False,
                "cat",
                docs,
                budget,
                excluded_urls=blocked,
            )
        docs, parts = merge_history_evidence(
            docs,
            parts,
            later_docs,
            later_parts,
            excluded_urls=blocked,
        )
        self.assertEqual({d["url"] for d in docs}, {SEED, PDF, HISTORY})
        self.assertEqual({p.url for p in parts}, {SEED, PDF, HISTORY})
        self.assertEqual(seen.count(PDF), 1)
        self.assertEqual(seen.count(hidden_pdf), 1)
        self.assertNotIn(unvisited_annex, seen)
        read.assert_called_once()
        overview = coverage + later_coverage
        self.assertEqual(
            [x for x in overview if x["issue"] == "privacy_excluded_page"],
            [{"issue": "privacy_excluded_page", "count": 1}],
        )
        self.assertIn(
            {"issue": "privacy_parent_attachments_not_reviewed", "kind": "scope_limit", "count": 1},
            overview,
        )
        preview = build_preview("cardedeu", MONTH, docs, parts, overview, captured_at=NOW)
        for marker in (private, hidden_pdf, redirect, alias, hidden_parent, unvisited_annex):
            self.assertNotIn(marker, json.dumps(preview))
            self.assertNotIn(marker, render_preview(preview))

    def test_history_deduplicates_verified_pdf_capture_but_keeps_new_bytes(self):
        day = "2026-12-19"
        final = OFFICIAL + "/media/final-annex.pdf"
        alias = OFFICIAL + "/media/same-annex.pdf"
        changed = OFFICIAL + "/media/revised-annex.pdf"
        other = OFFICIAL + "/media/different-final-annex.pdf"
        same_bytes = b"%PDF-1.6 same approved capture"
        different_bytes = b"%PDF-1.6 later revised capture"
        topic = "servei municipal del barri"
        replies = {
            PDF: same_bytes,
            alias: same_bytes,
            changed: different_bytes,
            other: same_bytes,
            HISTORY: page(
                "Acord anterior",
                "2024-06-02",
                f'<a href="{alias}">Annex original</a><a href="{changed}">Esmena</a>'
                f'<a href="{other}">Altre annex</a>',
            ),
            search_url(topic): f'<a href="{HISTORY}"><span class="title">Acord</span></a>'.encode(),
        }

        def fetch(url):
            return replies[url]

        fetch.effective_urls = {PDF: final, alias: final, changed: final}

        def pages(raw, **_):
            text = "Informació pública contrastada del centre durant el desembre."
            return [(1, text, "native"), (2, "Llista provisional de persones admeses", "native")]

        settings = {"name": "Cardedeu", "timezone": "Europe/Madrid", "feeds": []}
        snapshots = [{"url": PDF, "published": day, "title": "Annex", "seen": NOW, "digest": "1"}]
        budget = OcrBudget()
        captures = {}
        with patch("pipeline.evidence.read_pdf", side_effect=pages) as read:
            docs, parts, coverage = collect_evidence(
                settings,
                MONTH,
                fetch,
                snapshots=snapshots,
                ocr_budget=budget,
                captured_at=NOW,
                pdf_captures=captures,
            )
            later_docs, later_parts, later_coverage = collect_history(
                settings,
                MONTH,
                fetch,
                [topic],
                NOW,
                False,
                "cat",
                docs,
                budget,
                pdf_captures=captures,
            )
        docs, parts = merge_history_evidence(docs, parts, later_docs, later_parts)
        self.assertEqual({doc["url"] for doc in docs}, {PDF, alias, changed, other, HISTORY})
        self.assertEqual({p.url for p in parts}, {PDF, alias, changed, other, HISTORY})
        self.assertEqual(
            [call.args[0] for call in read.call_args_list],
            [same_bytes, different_bytes, same_bytes],
        )
        self.assertEqual(
            sum(
                row["count"]
                for row in coverage + later_coverage
                if row["issue"] == "privacy_excluded_page"
            ),
            3,
        )
        preview = build_preview(
            "cardedeu", MONTH, docs, parts, coverage + later_coverage, captured_at=NOW
        )
        self.assertEqual(
            len(
                [
                    row
                    for row in preview["coverage"]
                    if row["issue"] == "pdf_native_layer_unverified"
                ]
            ),
            3,
        )

    def test_pdf_alias_approval_and_publication_are_independent_of_ingest_order(self):
        from pipeline.evidence_writer import allowed_source_rules, source_index

        unapproved = OFFICIAL + "/media/unknown-annex.pdf"
        approved = OFFICIAL + "/media/approved-annex.pdf"
        final = OFFICIAL + "/media/final-annex.pdf"
        day = "2026-12-19"

        def fetch(_):
            return b"%PDF-1.6 same capture"

        fetch.effective_urls = {unapproved: final, approved: final}
        dates = {unapproved: None, approved: day}
        text = "Informació pública contrastada del centre durant el desembre."
        rules = allowed_source_rules(json.dumps([approved, final]))
        settings = {"name": "Cardedeu", "timezone": "Europe/Madrid", "feeds": []}

        for order in ((unapproved, approved), (approved, unapproved)):
            with self.subTest(order=order):
                snapshots = [
                    {
                        "url": url,
                        "published": dates[url],
                        "title": "Annex públic",
                        "seen": NOW,
                        "digest": "1",
                    }
                    for url in order
                ]
                with patch(
                    "pipeline.evidence.read_pdf",
                    return_value=[
                        (1, text, "native"),
                        (2, "Llista provisional de persones admeses", "native"),
                    ],
                ) as read:
                    docs, parts, coverage = collect_evidence(
                        settings, MONTH, fetch, snapshots=snapshots, captured_at=NOW
                    )
                self.assertEqual({doc["url"]: doc["published"] for doc in docs}, dates)
                read.assert_called_once()
                self.assertIn({"issue": "privacy_excluded_page", "count": 1}, coverage)
                preview = build_preview("cardedeu", MONTH, docs, parts, coverage, captured_at=NOW)
                accepted, omitted = source_index(preview, rules=rules, require_effective_url=True)
                self.assertEqual(
                    [(p.url, period) for p, period, _, _ in accepted.values()],
                    [(approved, "current")],
                )
                self.assertEqual(omitted["unapproved_source"], 1)

    def test_later_privacy_exclusion_cleans_all_observed_aliases_and_keeps_independent_child(self):
        primary = OFFICIAL + "/media/source-a.pdf"
        secondary = OFFICIAL + "/media/source-b.pdf"
        final = OFFICIAL + "/media/final-private-source.pdf"
        excluded = OFFICIAL + "/media/source-c.pdf"
        day = "2026-12-19"
        term = "servei municipal del barri"
        marker = "Llista provisional de persones admeses: PRIVATE-SOURCE-MARKER"
        replies = {
            primary: b"%PDF-1.6 same capture",
            secondary: b"%PDF-1.6 same capture",
            excluded: b"%PDF-1.6 same capture",
            PDF: b"%PDF-1.6 independent annex",
            HISTORY: page(
                "Acord anterior",
                "2024-06-02",
                f"<p>Aquest avís oficial permet consultar els antecedents del servei.</p>"
                f'<a href="{excluded}">{marker}</a>',
            ),
            search_url(term): f'<a href="{HISTORY}"><span class="title">Acord</span></a>'.encode(),
        }

        def fetch(url):
            return replies[url]

        fetch.effective_urls = {url: final for url in (primary, secondary, excluded)}
        snapshots = [
            {
                "url": url,
                "published": day,
                "title": "Annex públic",
                "parent": parent,
                "seen": NOW,
                "digest": "1",
            }
            for url, parent in ((primary, None), (secondary, None), (PDF, secondary))
        ]
        settings = {"name": "Cardedeu", "timezone": "Europe/Madrid", "feeds": []}
        blocked, aliases, captures = set(), set(), {}
        budget = OcrBudget()
        with patch(
            "pipeline.evidence.read_pdf",
            return_value=[
                (1, "Informació pública contrastada del centre durant el desembre.", "native")
            ],
        ) as read:
            docs, parts, coverage = collect_evidence(
                settings,
                MONTH,
                fetch,
                snapshots=snapshots,
                captured_at=NOW,
                excluded_urls=blocked,
                pdf_captures=captures,
                resolved_aliases=aliases,
                ocr_budget=budget,
            )
            later_docs, later_parts, later_coverage = collect_history(
                settings,
                MONTH,
                fetch,
                [term],
                NOW,
                False,
                "cat",
                docs,
                budget,
                excluded_urls=blocked,
                pdf_captures=captures,
                resolved_aliases=aliases,
            )
        self.assertEqual(read.call_count, 2)
        self.assertEqual(aliases, {(primary, final), (secondary, final), (excluded, final)})
        for has_alias_record in (True, False):
            with self.subTest(has_alias_record=has_alias_record):
                # An observed redirect must still sanitize parent references even if
                # that alias's record didn't survive source extraction.
                source_docs = [dict(d) for d in docs if has_alias_record or d["url"] != secondary]
                cleaned, chosen = merge_history_evidence(
                    source_docs,
                    parts,
                    later_docs,
                    later_parts,
                    excluded_urls=blocked.copy(),
                    resolved_aliases=aliases,
                )
                retained = {d["url"]: d for d in cleaned}
                self.assertEqual(set(retained), {PDF, HISTORY})
                self.assertIsNone(retained[PDF]["parent"])
                self.assertTrue(retained[PDF]["is_attachment"])
                self.assertEqual(retained[PDF]["relation_date"], "parent_date")
                self.assertEqual(retained[PDF]["published"], day)
                self.assertEqual({p.url for p in chosen}, {PDF, HISTORY})
                preview = build_preview(
                    "cardedeu", MONTH, cleaned, chosen, coverage + later_coverage, captured_at=NOW
                )
                for channel in (json.dumps(preview), render_preview(preview)):
                    for url in (primary, secondary, final, excluded):
                        self.assertNotIn(url, channel)
                    self.assertNotIn(marker, channel)

    def test_document_limit_counts_distinct_pending_eligible_urls(self):
        excluded = OFFICIAL + "/media/excluded.pdf"
        fresh = OFFICIAL + "/media/one-pending.pdf"
        known = (
            f'<a href="{SEED}" type="application/pdf">Visitada</a>'
            f'<a href="{excluded}">Exclosa</a><a href="{PDF}">Ja capturada</a>'
        )
        for n in (0, 1):
            with self.subTest(pending=n):
                body = "<p>La informació pública del nou servei municipal ja està disponible.</p>"
                body += known
                if n:
                    body += f'<a href="{fresh}">Pendent</a>' * 2
                fetch = unittest.mock.Mock(return_value=page("Avís", "2026-12-19", body))
                fetch.effective_urls = {}
                _, _, coverage = collect_evidence(
                    {"name": "Cardedeu"},
                    MONTH,
                    fetch,
                    seeds=[SEED],
                    max_documents=1,
                    skip_urls={PDF},
                    excluded_urls={excluded},
                )
                fetch.assert_called_once_with(SEED)
                expected = [{"issue": "document_limit", "remaining": 1}] if n else []
                self.assertEqual(
                    [row for row in coverage if row["issue"] == "document_limit"], expected
                )

    def test_later_exclusion_removes_previous_redirect_alias_but_not_its_annex(self):
        day = "2026-12-19"
        url = OFFICIAL + "/actualitat/previous-private-alias"
        final = OFFICIAL + "/actualitat/blocked-final-source"
        alternate = OFFICIAL + "/actualitat/blocked-new-alias"
        parent = {"url": url, "title": "Avís inicial", "effective_url": final}
        annex = {"url": PDF, "parent": url, "is_attachment": True, "relation_date": "parent_date"}
        first = [
            Passage(url, "Avís inicial", NOW, "test-1", "Text de l’avís descartat.", published=day),
            Passage(
                PDF, "Annex públic", NOW, "test-2", "Text de l’annex comprovat.", 1, day, "native"
            ),
        ]
        omitted = {final, alternate}
        docs, parts = merge_history_evidence([parent, annex], first, [], [], excluded_urls=omitted)
        self.assertEqual(docs, [annex])
        self.assertEqual(parts, [first[1]])
        self.assertIsNone(annex["parent"])
        self.assertTrue(annex["is_attachment"])
        self.assertEqual(annex["relation_date"], "parent_date")
        self.assertIn(url, omitted)

    def test_cli_redacts_an_annex_parent_excluded_only_by_history_search(self):
        day = "2026-12-19"
        prior_day = "2024-06-02"
        archived_private = OFFICIAL + "/actualitat/private-second-pass-marker"
        archived_public = OFFICIAL + "/actualitat/approved-second-pass"
        another_pdf = OFFICIAL + "/media/approved-annex.pdf"
        docket = "servei municipal del barri"
        false_docket = "circuit itinerant escolar"
        marker = "Llista provisional de persones admeses: PRIVATE-SECOND-PASS-TEXT"
        replies = {
            SEED: page(
                "Circuit itinerant escolar: servei municipal del barri",
                day,
                "<p>El servei municipal del barri afegeix un torn i publica un avís.</p>",
            ),
            DISTRACTOR: page(
                "Servei municipal del barri: calendari",
                day,
                "<p>El servei municipal del barri publica un calendari nou.</p>",
            ),
            PDF: b"%PDF-1.6 current annex",
            another_pdf: b"%PDF-1.6 another current annex",
            archived_private: page(marker, prior_day, f"<p>{marker} no s’ha de propagar.</p>"),
            archived_public: page(
                "Acord sobre el servei municipal del barri",
                prior_day,
                "<p>El servei municipal del barri comença un cicle d’activitats.</p>",
            ),
            search_url(docket): (
                f'<a href="{archived_private}"><span class="title">Resultat anterior</span></a>'
                f'<a href="{archived_public}"><span class="title">Acord anterior</span></a>'
            ).encode(),
        }
        seen = []

        def fetch(url):
            seen.append(url)
            return replies[url]

        fetch.client = SimpleNamespace(close=lambda: None)
        with tempfile.TemporaryDirectory() as temp:
            top = Path(temp)
            ledger = top / "diari.sqlite"
            with sqlite3.connect(ledger) as db:
                db.execute(
                    "CREATE TABLE versions (town TEXT, url TEXT, published TEXT, seen TEXT, "
                    "digest TEXT, title TEXT, parent TEXT, excerpt TEXT, revision INTEGER)"
                )
                db.executemany(
                    "INSERT INTO versions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        ("cardedeu", url, pub, NOW, str(i), title, parent, "", 1)
                        for i, (url, pub, title, parent) in enumerate(
                            (
                                (
                                    SEED,
                                    day,
                                    "Circuit itinerant escolar: servei municipal del barri",
                                    None,
                                ),
                                (DISTRACTOR, day, "Servei municipal del barri: calendari", None),
                                (
                                    PDF,
                                    day,
                                    "Circuit itinerant escolar: annex",
                                    archived_private,
                                ),
                                (
                                    another_pdf,
                                    day,
                                    "Annex del servei municipal del barri",
                                    archived_public,
                                ),
                                (archived_private, prior_day, marker, None),
                                (archived_public, prior_day, "Acord anterior", None),
                            ),
                            1,
                        )
                    ],
                )
            output = top / "private" / "2026-12"
            with (
                patch("pipeline.evidence.VAR", top),
                patch("pipeline.evidence.OfficialWeb", return_value=fetch),
                patch(
                    "pipeline.evidence.config",
                    return_value={
                        "name": "Cardedeu",
                        "timezone": "Europe/Madrid",
                        "feeds": [],
                    },
                ),
                patch(
                    "pipeline.evidence.read_pdf",
                    return_value=[
                        (
                            1,
                            "Annex públic del servei municipal del barri amb informació contrastada.",
                            "native",
                        )
                    ],
                ),
            ):
                main(
                    ["cardedeu", "--month", MONTH, "--ledger", str(ledger), "--output", str(output)]
                )
            raw = (output / "evidence.json").read_text()
            html = (output / "preview.html").read_text()
            result = json.loads(raw)

        self.assertIn(search_url(docket), seen)
        self.assertNotIn(search_url(false_docket), seen)
        self.assertEqual(suggest_dossiers(result["documents"], MONTH), [docket])
        self.assertLess(seen.index(PDF), seen.index(archived_private))
        docs = {doc["url"]: doc for doc in result["documents"]}
        self.assertIsNone(docs[PDF]["parent"])
        self.assertEqual(docs[PDF]["relation_date"], "parent_date")
        self.assertEqual(docs[PDF]["published"], day)
        self.assertEqual(docs[another_pdf]["parent"], archived_public)
        self.assertEqual(docs[another_pdf]["relation_date"], "parent_date")
        self.assertIn(archived_public, docs)
        self.assertNotIn(archived_private, docs)
        for channel in (raw, html):
            self.assertNotIn("private-second-pass-marker", channel)
            self.assertNotIn("PRIVATE-SECOND-PASS-TEXT", channel)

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

    def test_publication_requires_metadata_or_a_bare_date_by_the_heading(self):
        for body in (
            '<main><h1>Avís</h1><p class="date">Termini: 12 de gener de 2027</p></main>',
            '<main><h1>Agenda</h1><div class="detall-data">Concert: 12 de gener de 2027</div></main>',
            '<main><h1>Agenda</h1><p>Programa</p><p class="date">12 de gener de 2027</p></main>',
            "<main><h1>Agenda</h1><p>12 de gener de 2027</p></main>",
        ):
            self.assertIsNone(published_html(body.encode()))
        self.assertEqual(
            published_html(
                '<main><h1>Avís</h1><div class="date">Dijous, 17 de desembre de 2026</div></main>'.encode()
            ),
            "2026-12-17",
        )
        self.assertEqual(
            published_html(
                '<main><p class="date">Data de publicació: 30 de desembre de 2026</p></main>'.encode()
            ),
            "2026-12-30",
        )
        self.assertIsNone(
            published_html(
                b'<meta name="x" property="article:published_time" content="2026-12-29">'
                b'<time itemprop="datePublished" datetime="2026-12-30"></time>'
            )
        )

    def test_explicit_offset_changes_local_day_but_pure_date_never_moves(self):
        for raw, expected in (
            ("2026-12-31T23:30:00Z", "2027-01-01"),
            ("2027-01-01T00:30:00+03:00", "2026-12-31"),
            ("2026-07-01T22:30:00+00:00", "2026-07-02"),
            ("2026-12-31", "2026-12-31"),
            ("2026-12-31T23:30:00", None),
        ):
            site = f'<meta property="article:published_time" content="{raw}">'.encode()
            self.assertEqual(published_html(site), expected)

    def test_native_pdf_text_does_not_assert_visual_coverage(self):
        p = Passage(PDF, "Annex", NOW, "a" * 64, "Text natiu", 1, "2026-12-17", "native")
        doc = {"url": PDF, "pages": [{"page": 1, "method": "native"}]}
        preview = build_preview("cardedeu", MONTH, [doc], [p], [], captured_at=NOW)
        self.assertEqual(preview["status"], "review_required")
        self.assertEqual(
            preview["coverage"],
            [
                {"url": PDF, "issue": "pdf_native_layer_unverified", "kind": "scope_limit"},
            ],
        )
        self.assertIn("pdf_native_layer_unverified", render_preview(preview))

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

    def test_partial_selected_historical_or_undated_pdf_is_visible_in_both_modes(self):
        current = SEED + "current.pdf"
        irrelevant = SEED + "irrelevant.pdf"

        def doc(url, publication):
            return [
                Passage(
                    url,
                    "Annex",
                    NOW,
                    "a" * 64,
                    "L’observatori del torrent hi figura amb la descripció oficial signada.",
                    1,
                    publication,
                    "native",
                ),
                Passage(
                    url,
                    "Annex",
                    NOW,
                    "a" * 64,
                    "Una pàgina addicional sobre qüestions diferents.",
                    2,
                    publication,
                    "native",
                ),
            ]

        unmatched = Passage(
            irrelevant,
            "Un altre projecte",
            NOW,
            "b" * 64,
            "Descripció d’un projecte diferent.",
            2,
            "2024-06-02",
            "native",
        )
        expected = [
            {"url": url, "pages": [2], "issue": "pdf_pages_not_selected"} for url in (PDF, current)
        ]
        for publication in (None, "2026-10-25"):
            for include_month in (True, False):
                with self.subTest(publication=publication, include_month=include_month):
                    coverage = []
                    chosen, _ = selected_passages(
                        [*doc(PDF, publication), *doc(current, "2026-12-17"), unmatched],
                        ["observatori del torrent"],
                        MONTH,
                        include_month=include_month,
                        coverage=coverage,
                    )
                    self.assertEqual({(p.url, p.page) for p in chosen}, {(PDF, 1), (current, 1)})
                    self.assertCountEqual(coverage, expected)
                    preview = build_preview(
                        "cardedeu", MONTH, [], chosen, coverage, captured_at=NOW
                    )
                    self.assertEqual(preview["status"], "review_required")
                    self.assertTrue(all(c["kind"] == "scope_limit" for c in preview["coverage"]))
                    self.assertEqual(render_preview(preview).count("pàgines 2"), 2)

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
        scope = [
            {"url": SEED, "issue": "not_auto_discovered"},
            {"issue": "privacy_parent_attachments_not_reviewed", "kind": "scope_limit", "count": 1},
        ]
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
