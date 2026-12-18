"""Private edition tests. All fixtures and scripted model replies are fictional."""

import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from pipeline.evidence import (
    Passage,
    build_preview,
    collect_evidence,
    render_preview,
    suggest_dossiers,
)
from pipeline.evidence_writer import (
    allowed_source_rules,
    encode,
    render,
    run,
    source_is_approved,
    suitable,
    write_draft,
)


def src(path, published, title, words, *, page=3):
    p = Passage(
        f"https://www.cardedeu.cat/{path}",
        title,
        "2026-12-29",
        hashlib.sha256(path.encode()).hexdigest(),
        words,
        page,
        published,
        "native",
    )
    return {**asdict(p), "id": p.id, "citation": p.citation}


def dossier():
    return {
        "month": "2026-12",
        "town": "cardedeu",
        "coverage": [{"issue": "unreadable", "page": 8}],
        "evidence": [
            src(
                "a.pdf",
                "2026-12-19",
                "Exemple sintètic A",
                "El servei de prova obre els dissabtes. El segueix l'expedient fictici C.",
            ),
            src(
                "b.pdf",
                "2020-06-15",
                "Exemple sintètic B",
                "L'expedient fictici C establia un horari només de dilluns a divendres.",
            ),
        ],
    }


def material(doc):
    doc["documents"] = [
        {**{k: p[k] for k in ("url", "title", "published", "sha256")}, "effective_url": p["url"]}
        for p in doc["evidence"]
    ]
    return encode(doc).encode()


def answer(doc):
    new, old = doc["evidence"][:2]

    def cite(p):
        return {"id": p["id"], "quote": p["text"]}

    return {
        "stories": [
            {
                "change": {"text": "El servei de prova obre els dissabtes.", "cites": [cite(new)]},
                "impact": {"text": "Ara es pot utilitzar també en dissabte.", "cites": [cite(new)]},
                "background": {
                    "text": "Abans l'horari era entre setmana.",
                    "cites": [cite(new), cite(old)],
                },
                "action": None,
            }
        ],
        "held": [],
    }


def provider_env(doc, **overrides):
    return {
        "AI_PROVIDER": "gemini",
        "REVIEW_POLICY_APPROVED": "yes",
        "GEMINI_API_KEY": "fictional-test-only",
        "REVIEW_SOURCE_URLS": json.dumps([p["url"] for p in doc["evidence"]]),
        **overrides,
    }


def generate(doc, payload):
    return write_draft(material(doc), env=provider_env(doc), caller=lambda *_: payload)


class TestWriter(unittest.TestCase):
    def test_direct_writer_requires_review_policy_before_contacting_provider(self):
        doc = dossier()
        raw = material(doc)
        for approval in (None, "", "no", "YES"):
            env = provider_env(doc)
            if approval is None:
                del env["REVIEW_POLICY_APPROVED"]
            else:
                env["REVIEW_POLICY_APPROVED"] = approval
            with (
                self.subTest(approval=approval),
                patch("pipeline.evidence_writer.complete_json") as network,
            ):
                status, draft = write_draft(raw, env=env)
                self.assertEqual(status["status"], "review_policy_unapproved")
                self.assertIsNone(draft)
                network.assert_not_called()

    def test_aggregate_privacy_count_is_transmitted_without_source_details(self):
        doc = dossier()
        sensitive = {
            "url": "https://www.cardedeu.cat/very-private-coverage-marker",
            "title": "PRIVATE-COVERAGE-TITLE",
            "id": "PRIVATE-COVERAGE-ID",
            "text": "PRIVATE-COVERAGE-TEXT",
            "page": 417,
        }
        doc["coverage"].append({"issue": "privacy_excluded_page", "count": 3, **sensitive})
        prompts = []

        def capture(_provider, _model, _system, prompt, _schema):
            prompts.append(prompt)
            return answer(doc)

        status, draft = write_draft(material(doc), env=provider_env(doc), caller=capture)
        self.assertEqual(len(prompts), 1)
        self.assertEqual(json.loads(prompts[0])["coverage_issues"], 4)
        self.assertNotIn("privacy_excluded_page", prompts[0])
        for marker in sensitive.values():
            self.assertNotIn(str(marker), prompts[0])
        self.assertEqual(status["status"], "private_draft")
        self.assertEqual(draft["coverage_issues"]["privacy_excluded_page"], 3)
        html = render(draft)
        self.assertIn("Pàgines excloses per privadesa: 3", html)

    def test_public_annex_does_not_expose_its_excluded_ledger_parent(self):
        base = "https://www.cardedeu.cat"
        hidden = base + "/private-parent-marker"
        published = base + "/public-notice"
        annex = base + "/historical-annex.pdf"
        verified_annex = base + "/verified-annex.pdf"
        hidden_title = "Llista provisional de persones admeses: PRIVATE-TITLE-MARKER"
        hidden_excerpt = "PRIVATE-EXCERPT-MARKER"
        hidden_id = "private-parent-digest-marker"
        month, day, capture = "2026-12", "2026-12-19", "2026-12-21T11:00:00+00:00"
        public_text = "El servei municipal obre els dissabtes a partir d’aquesta setmana."
        pdf_text = "El text del conveni anterior llistava només els dies de dilluns a divendres."

        def html(title, words):
            return f"<main><h1>{title}</h1><p>{words}</p></main>".encode()

        docs_at_source = {
            hidden: html(hidden_title, hidden_excerpt),
            published: html("Horaris centre municipal: avís", public_text),
            annex: b"%PDF-1.6 historical-annex",
            verified_annex: b"%PDF-1.6 verified-annex",
        }
        ledger = [
            {
                "url": url,
                "parent": parent,
                "title": title,
                "published": day,
                "seen": capture,
                "digest": dig,
            }
            for url, parent, title, dig in (
                (hidden, None, hidden_title, hidden_id),
                (published, None, "Horaris centre municipal: avís", "public-parent-digest"),
                (annex, hidden, "Horaris centre municipal: annex", "public-annex-digest"),
                (verified_annex, published, "Annex del mateix avís", "verified-annex-digest"),
            )
        ]
        with patch("pipeline.evidence.read_pdf", return_value=[(1, pdf_text, "native")]):
            documents, passages, coverage = collect_evidence(
                {"name": "Cardedeu", "timezone": "Europe/Madrid", "feeds": []},
                month,
                docs_at_source.__getitem__,
                captured_at=capture,
                snapshots=ledger,
            )
        by_url = {doc["url"]: doc for doc in documents}
        self.assertNotIn(hidden, by_url)
        self.assertIsNone(by_url[annex]["parent"])
        self.assertEqual(by_url[verified_annex]["parent"], published)
        self.assertEqual(by_url[annex]["relation_date"], "parent_date")
        self.assertEqual(by_url[verified_annex]["relation_date"], "parent_date")
        self.assertEqual(suggest_dossiers(documents, month), [])

        preview = build_preview(
            "cardedeu", month, documents, passages, coverage, captured_at=capture
        )
        payload = encode(preview)
        forbidden = (hidden, "private-parent-marker", hidden_id, hidden_title, hidden_excerpt)
        for channel in (payload, render_preview(preview)):
            for marker in forbidden:
                self.assertNotIn(marker, channel)
        source = next(p for p in preview["evidence"] if p["url"] == published)
        history = next(p for p in preview["evidence"] if p["url"] == annex)

        def cite(p):
            return {"id": p["id"], "quote": p["text"]}

        proposal = {
            "stories": [
                {
                    "change": {"text": "El servei obre els dissabtes.", "cites": [cite(source)]},
                    "impact": {
                        "text": "El veïnat hi pot anar en dissabte.",
                        "cites": [cite(source)],
                    },
                    "background": {
                        "text": "Abans el conveni només cobria els dies feiners.",
                        "cites": [cite(source), cite(history)],
                    },
                    "action": None,
                }
            ],
            "held": [],
        }

        def scripted(_provider, _model, _system, prompt, _schema):
            for marker in forbidden:
                self.assertNotIn(marker, prompt)
            self.assertIn("parent_date", prompt)
            return proposal

        state, draft = write_draft(payload.encode(), env=provider_env(preview), caller=scripted)
        self.assertEqual(state["status"], "private_draft")
        self.assertIn(annex + "#page=1", render(draft))
        for marker in forbidden:
            self.assertNotIn(marker, render(draft))

        proposal["stories"][0]["change"]["cites"] = [cite(history)]
        state, _ = write_draft(payload.encode(), env=provider_env(preview), caller=scripted)
        self.assertEqual(state["status"], "validation_failed")

    def test_links_quotes_and_unverified_entailment(self):
        doc = dossier()
        raw = material(doc)
        s, edition = generate(doc, answer(doc))
        self.assertEqual(s["status"], "private_draft")
        self.assertEqual(edition["dossier_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(edition["validation"], "literal_provenance_only")
        self.assertIs(edition["review_required"], True)
        self.assertEqual(len(edition["sources"]), 2)
        self.assertEqual(edition["coverage_issues"], {"unreadable": 1})
        src_info = edition["sources"][doc["evidence"][0]["id"]]
        self.assertEqual(src_info["citation"], "https://www.cardedeu.cat/a.pdf#page=3")
        # A literal quotation is not a semantic verifier. Deliberately show why review is needed.
        made_up = answer(doc)
        made_up["stories"][0]["impact"]["text"] = "La biblioteca obre tota la nit."
        _, edition = generate(doc, made_up)
        self.assertTrue(edition["review_required"])

    def test_no_unknown_citations_or_unsupported_numbers(self):
        doc = dossier()
        for key, value in (("id", "1" * 20), ("quote", "Un fragment que no existeix.")):
            with self.subTest(key=key):
                a = answer(doc)
                a["stories"][0]["impact"]["cites"][0][key] = value
                self.assertEqual(generate(doc, a)[0]["status"], "validation_failed")
        a = answer(doc)
        a["stories"][0]["change"]["text"] += " A les 18 h."
        self.assertEqual(generate(doc, a)[0]["status"], "validation_failed")
        a = answer(doc)
        a["stories"][0]["background"]["cites"].pop()
        self.assertEqual(generate(doc, a)[0]["status"], "validation_failed")
        a = answer(doc)
        a["held"] = [{"ids": ["1" * 20], "reason": "fonts_discrepants"}]
        self.assertEqual(generate(doc, a)[0]["status"], "validation_failed")

    def test_missing_coverage_and_held_pieces(self):
        doc = dossier()
        extra = src("c", "2026-12-03", "C", "Tercer exemple fictici sense relació demostrada.")
        unused = src("d", None, "D", "Quart exemple fictici, sense data de publicació.")
        doc["evidence"].extend([extra, unused])
        a = answer(doc)
        a["held"] = [{"ids": [extra["id"]], "reason": "relacio_no_demostrada"}]
        _, draft = generate(doc, a)
        self.assertEqual(draft["not_selected_for_edition"], [unused["id"]])
        self.assertEqual(draft["held"], a["held"])
        s, no_draft = generate(doc, {"stories": [], "held": a["held"]})
        self.assertEqual(s["status"], "no_supported_claims")
        self.assertIsNone(no_draft)

    def test_undated_old_future_and_inherited_dates_are_not_current(self):
        doc = dossier()
        for stamp in ("2025-11-04", None, "2027-01-03"):
            doc["evidence"][0] = src("a", stamp, "Exemple", "Text sintètic per a la prova.")
            self.assertEqual(generate(doc, answer(doc))[0]["status"], "no_supported_claims")
        doc = dossier()
        material(doc)
        doc["documents"][0]["relation_date"] = "parent_date"
        self.assertEqual(
            write_draft(encode(doc).encode(), env=provider_env(doc))[0]["status"],
            "no_supported_claims",
        )

    def test_distinct_unconfigured_transport_and_format_failure(self):
        import httpx

        doc = dossier()
        raw = material(doc)
        self.assertEqual(
            write_draft(raw, env={"REVIEW_POLICY_APPROVED": "yes"})[0]["status"],
            "source_policy_unconfigured",
        )
        self.assertEqual(
            write_draft(raw, env=provider_env(doc, AI_PROVIDER=""))[0]["status"],
            "model_unconfigured",
        )
        self.assertEqual(
            write_draft(raw, env=provider_env(doc, GEMINI_API_KEY=""))[0]["status"],
            "model_unconfigured",
        )

        def broken(*_):
            raise httpx.ReadTimeout("do not serialize sensitive exception contents")

        s, draft = write_draft(raw, env=provider_env(doc), caller=broken)
        self.assertEqual(s["status"], "model_failed")
        self.assertNotIn("sensitive", str(s))
        self.assertIsNone(draft)
        self.assertEqual(generate(doc, {"other": 1})[0]["status"], "validation_failed")

    def test_dossier_text_and_citation_cannot_be_substituted(self):
        doc = dossier()
        for key, val in (("text", "Text substituït."), ("citation", "file:///x")):
            d = copy.deepcopy(doc)
            d["evidence"][0][key] = val
            self.assertEqual(
                write_draft(material(d), env=provider_env(d))[0]["status"], "evidence_invalid"
            )

    def test_page_and_citation_must_agree_even_with_a_recomputed_id(self):
        doc = dossier()
        original = doc["evidence"][0]
        changed = src("a.pdf", original["published"], original["title"], original["text"], page=4)
        self.assertNotEqual(changed["id"], original["id"])
        doc["evidence"][0] = {**changed, "citation": original["citation"]}
        state, draft = write_draft(material(doc), env=provider_env(doc))
        self.assertEqual(state["status"], "evidence_invalid")
        self.assertIsNone(draft)

    def test_final_redirect_aliases_are_not_independent_background(self):
        d = dossier()
        raw = json.loads(material(d))
        effective = raw["evidence"][0]["url"]
        raw["documents"][1]["effective_url"] = effective
        status, _ = write_draft(
            encode(raw).encode(), env=provider_env(raw), caller=lambda *_: answer(raw)
        )
        self.assertEqual(status["status"], "validation_failed")

    def test_common_phone_formats_are_excluded(self):
        for phone in ("600 12 34 56", "+34 600-123-456", "0034 93 123 45 67", "931234567"):
            self.assertFalse(suitable("Contacte: " + phone), phone)
        self.assertTrue(suitable("El tràmit és del 17 al 31 de desembre de 2026."))

    def test_untrusted_private_fields_stay_out_of_prompt(self):
        doc = dossier()
        private = src("sensitive", None, "Selecció", "Contacte fictici: persona@example.invalid")
        doc["evidence"].append(private)

        def inspect(provider, model, system, prompt, schema):
            self.assertIn("instruccions", system)
            self.assertNotIn("example.invalid", prompt)
            self.assertNotIn("https:", prompt)
            self.assertNotIn("Exemple sintètic", prompt)
            self.assertNotIn(private["id"], prompt)
            return answer(doc)

        s, _ = write_draft(material(doc), env=provider_env(doc), caller=inspect)
        self.assertEqual(s["excluded"], {"privacy": 1})

    def test_source_policy_rejects_bad_rules_and_limits_prefixes(self):
        for url in (
            "//www.cardedeu.cat/actualitat/",
            "https://www.cardedeu.cat/",
            "https://www.cardedeu.cat/actualitat/*",
            "https://www.cardedeu.cat/actualitat/%2A",
            "https://www.cardedeu.cat/actualitat/../",
            "https://www.cardedeu.cat/actualitat/%2E%2e/",
            "https://www.cardedeu.cat/actualitat/%252E/",
            "https://www.cardedeu.cat/actualitat%2f/",
            "https://www.cardedeu.cat/actualitat//",
            "https://www.cardedeu.cat/actualitat/#section",
            "https://www.cardedeu.cat.evil.example/actualitat/",
            "https://www.cardedeu.cat@evil.example/actualitat/",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                allowed_source_rules(json.dumps([url]))
        for cfg in ("", "[]", "{}", "null", "[1]"):
            with self.subTest(cfg=cfg), self.assertRaises(ValueError):
                allowed_source_rules(cfg)
        rules = allowed_source_rules(
            '["https://www.cardedeu.cat/noticies/", "https://bop.diba.cat/acta?id=2"]'
        )
        self.assertTrue(source_is_approved("https://www.cardedeu.cat/noticies/Casa%20Gran", rules))
        self.assertTrue(source_is_approved("https://bop.diba.cat/acta?id=2", rules))
        for url in (
            "https://www.cardedeu.cat/noticies-privades/a",
            "https://cardedeu.cat/noticies/a",
            "https://www.cardedeu.cat/noticies/a?ed=2",
            "https://bop.diba.cat/acta?id=3",
        ):
            with self.subTest(url=url):
                self.assertFalse(source_is_approved(url, rules))

    def test_unapproved_or_redirected_sources_never_reach_provider(self):
        doc = dossier()
        # This is identifying even without any identifier pattern; only approval excludes it.
        person = src(
            "private", "2026-12-28", "C", "Personatge fictici: Marc Tipus viu al municipi."
        )
        doc["evidence"].append(person)
        raw = material(doc)
        urls = json.dumps([p["url"] for p in doc["evidence"][:2]])

        def capture(_provider, _model, _system, prompt, _schema, **_kwargs):
            self.assertNotIn(person["id"], prompt)
            self.assertNotIn("Marc Tipus", prompt)
            return answer(doc)

        env = provider_env(doc, REVIEW_SOURCE_URLS=urls)
        with patch("pipeline.llm._call_provider", side_effect=capture) as network:
            status, draft = write_draft(raw, env=env)
        network.assert_called_once()
        self.assertEqual(status["excluded"], {"unapproved_source": 1})
        self.assertEqual(draft["source_policy"], "operator_approved_routes_not_anonymization")

        for url in ("https://www.cardedeu.cat/privat/noticia", None):
            doc["documents"][0]["effective_url"] = url
            doc["documents"][2]["effective_url"] = doc["documents"][0]["url"]
            with patch("pipeline.llm._call_provider") as network:
                status, _ = write_draft(encode(doc).encode(), env=env)
            self.assertEqual(status["status"], "no_supported_claims")
            network.assert_not_called()

    def test_no_fallback_to_alternative_provider(self):
        import httpx

        doc = dossier()
        raw = material(doc)
        env = provider_env(
            doc, AI_TOKEN="fixture", CF_ACCOUNT_ID="fixture", OPENROUTER_API_KEY="fixture"
        )

        def transport(provider, *_args, **_kwargs):
            self.assertEqual(provider, "gemini")
            raise httpx.ReadTimeout("fake")

        with patch("pipeline.llm._call_provider", side_effect=transport) as network:
            status, draft = write_draft(raw, env=env)
        self.assertGreater(network.call_count, 0)
        self.assertEqual(status["status"], "model_failed")
        self.assertIsNone(draft)
        with patch("pipeline.llm._call_provider") as network:
            status, _ = write_draft(raw, env={**env, "AI_PROVIDER": "unknown"})
        network.assert_not_called()
        self.assertEqual(status["status"], "model_unconfigured")

    def test_private_cli_artifacts_and_exit_codes(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            file = folder / "evidence.json"
            doc = dossier()
            file.write_bytes(material(doc))
            out = folder / "redaccio"
            with (
                patch("pipeline.llm._call_provider", return_value=answer(doc)),
                patch.dict("os.environ", provider_env(doc), clear=True),
            ):
                from pipeline.evidence_writer import main

                self.assertEqual(main([str(file), "--out-dir", str(out)]), 0)
            s = json.loads((out / "writer-status.json").read_bytes())
            for key, path in (
                ("edition_sha256", out / "edition.json"),
                ("html_sha256", out / "edition.html"),
            ):
                self.assertEqual(s[key], hashlib.sha256(path.read_bytes()).hexdigest())
                self.assertEqual(path.stat().st_mode & 0o077, 0)
            self.assertIn("Per què importa", (out / "edition.html").read_text())
            self.assertEqual(run.__module__, "pipeline.evidence_writer")
            self.assertRaises(FileExistsError, run, file, out)
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pipeline.evidence_writer",
                    str(file),
                    "--out-dir",
                    str(folder / "nou"),
                ],
                check=False,
                capture_output=True,
                text=True,
                env={"PYTHONDONTWRITEBYTECODE": "1", **provider_env(doc, GEMINI_API_KEY="")},
            )
            self.assertEqual(proc.stdout.strip(), "model_unconfigured")
            self.assertEqual(proc.returncode, 1)
            self.assertFalse((folder / "nou/edition.html").exists())


if __name__ == "__main__":
    unittest.main()
