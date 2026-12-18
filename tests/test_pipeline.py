import json
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zoneinfo import ZoneInfo

from pipeline.backup import snapshot
from pipeline.collect import (
    article_html,
    article_image,
    collect,
    extract_pdf,
    feed,
    feed_enclosures,
    is_reusable_image,
    iso_dmy,
    link,
    parse_bopb_search,
    parse_etauler_rss,
    record,
    save_media,
    save_meta,
)
from pipeline.editor import (
    Note,
    compose_edition,
    enrich,
    history,
    newsletter,
    parse_ai_payload,
    report,
    reserve,
)
from pipeline.llm import LLMFormatError, LLMQuotaExceeded, complete_json, configured_candidates
from pipeline.publish import NovetatItem, build_novetats, publish
from pipeline.store import ROOT, Local, migrate, town_dir
from pipeline.taxonomy import classify, clean_title, is_public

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

    def test_latin1_html_decoding(self):
        latin1 = "<main><h1>Ordenança d'obres</h1><p>Text en codificació antiga amb accents i ç.</p></main>".encode(
            "latin-1"
        )
        title, text, _ = article_html(latin1, BASE)
        self.assertEqual(title, "Ordenança d'obres")
        self.assertIn("codificació antiga amb accents i ç", text)

    def test_multipage_image_pdf_ocr_preserves_page_count(self):
        ocr_pages = []

        def fake_run(cmd, **kwargs):
            class Res:
                stdout = b""

            if cmd[0] == "pdftotext":
                Res.stdout = b"\f\f\f"
            elif cmd[0] == "pdftoppm":
                ocr_pages.append(cmd[cmd.index("-f") + 1])
            elif cmd[0] == "tesseract":
                Res.stdout = ("Contingut escanejat de la pàgina " + "x" * 90).encode()
            return Res()

        with patch("pipeline.collect.subprocess.run", side_effect=fake_run):
            text = extract_pdf(b"%PDF-1.7\nbody", ocr=True)
        self.assertEqual(ocr_pages, ["1", "2", "3"])
        self.assertIn("[p. 3]", text)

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

    def test_workers_ai_qwen3_response_parser(self):
        payload = {
            "result": {
                "choices": [
                    {
                        "message": {
                            "content": '<think>raonament intern</think>\n{"title":"Aprovació POUM","summary":"El ple aprova el programa.","evidence":"programa de participació","verify":"Confirmar data tallers"}'
                        }
                    }
                ]
            }
        }
        note = parse_ai_payload(payload)
        self.assertEqual(note.title, "Aprovació POUM")
        legacy = {
            "result": {
                "response": {
                    "title": "Nota",
                    "summary": "Resum breu",
                    "evidence": "text exacte verificat",
                    "verify": "Revisar PDF",
                }
            }
        }
        self.assertEqual(parse_ai_payload(legacy).title, "Nota")

    def test_etauler_and_bopb_collectors(self):
        et_rss = b"""<rss><channel><item>
          <title>ORDENANCA DE RESIDUS.</title>
          <link>https://tauler.seu-e.cat/detall?idEns=804620002&amp;idEdicte=ANU1</link>
          <pubDate>Thu, 10 Dec 2026 23:00:00 GMT</pubDate>
        </item></channel></rss>"""
        et_json = json.dumps(
            {
                "titol": "ORDENANÇA DE GESTIÓ DELS RESIDUS MUNICIPALS DE CARDEDEU.",
                "descripcio": "Exposició pública",
                "data_publicacio": "11/12/2026",
                "data_retirada": "27/01/2027",
                "classificacions": [{"concepte": "Matèria", "categoria": "Medi ambient"}],
            }
        ).encode()
        bopb_html = """
        <div class="card-body">
          <h3><a href="/anunci/4024848/poum-cardedeu">Ajuntament de Cardedeu</a></h3>
          <p>Aprovació del programa de participació ciutadana de l'Avanç del POUM.</p>
          <ul><li><span>Registre</span> : 202610192045</li><li><span>Data de publicació</span> : 11/12/2026</li></ul>
        </div>
        <div class="card-body">
          <h3><a href="/anunci/9999999/altre">Ajuntament de Vilanova</a></h3>
          <p>Subvencions diverses.</p>
          <ul><li><span>Registre</span> : 202610199999</li><li><span>Data de publicació</span> : 11/12/2026</li></ul>
        </div>
        <a class="page-link" rel="next" href="/resultats-cerca/2?bopb_cerca%5BparaulaClau%5D=Cardedeu">»</a>
        """.encode()
        bopb_html_p2 = """
        <div class="card-body">
          <h3><a href="/anunci/4024900/pressupost-cardedeu">Ajuntament de Cardedeu</a></h3>
          <p>Aprovació del pressupost 2027.</p>
          <ul><li><span>Registre</span> : 202610192099</li><li><span>Data de publicació</span> : 12/12/2026</li></ul>
        </div>
        """.encode()
        self.assertIsNone(iso_dmy("31/02/2026"))
        self.assertEqual(iso_dmy("11/12/2026"), "2026-12-11")
        with self.assertRaises(ValueError):
            parse_etauler_rss(
                b"<rss><channel><item><title>Sense enllac</title></item></channel></rss>",
                "https://tauler.seu-e.cat/api/rss?ens=804620002",
                ZoneInfo("Europe/Madrid"),
            )
        parsed_et = parse_etauler_rss(
            et_rss, "https://tauler.seu-e.cat/api/rss?ens=804620002", ZoneInfo("Europe/Madrid")
        )
        self.assertEqual(parsed_et[0]["id"], "ANU1")
        parsed_bopb, bopb_next = parse_bopb_search(
            bopb_html, "https://bop.diba.cat/resultats-cerca", "Cardedeu"
        )
        self.assertEqual(len(parsed_bopb), 1)
        self.assertEqual(parsed_bopb[0]["published"], "2026-12-11")
        self.assertIn("/resultats-cerca/2", bopb_next)

        multi_cfg = {
            "name": "Cardedeu",
            "timezone": "Europe/Madrid",
            "manual": [],
            "feeds": [
                {
                    "kind": "etauler",
                    "url": "https://tauler.seu-e.cat/api/rss?ens=804620002",
                    "ens": "804620002",
                    "source": "e-Tauler",
                },
                {
                    "kind": "bopb",
                    "url": "https://bop.diba.cat/resultats-cerca",
                    "query": "Cardedeu",
                    "source": "BOPB",
                },
            ],
        }

        def fake_fetch(url):
            if "api/rss" in url:
                return et_rss
            if "api/edictes/ANU1" in url:
                return et_json
            if "/resultats-cerca/2" in url:
                return bopb_html_p2
            if "bop.diba.cat" in url:
                return bopb_html
            raise KeyError(url)

        res = collect(self.db, "cardedeu", fake_fetch, settings=multi_cfg, now=NOW)
        self.assertEqual(res["errors"], {})
        self.assertEqual(res["changes"], 3)
        approved_url = "https://bop.diba.cat/anunci/4024848/poum-cardedeu"
        with patch(
            "pipeline.publish.history",
            return_value=({approved_url: ("2026-12-17", "El nou POUM")}, ("El nou POUM",)),
        ):
            items = build_novetats(self.db, "cardedeu", now=NOW)
        self.assertEqual(len(items), 3)
        by_url = {it["sourceUrl"]: it for it in items}
        et_item = next(it for it in items if it["source"] == "e-Tauler")
        self.assertEqual(et_item["expires"], "2027-01-27")
        self.assertIsNone(et_item["topic"])
        self.assertEqual(by_url[approved_url]["topic"], "El nou POUM")
        self.assertIsNone(
            by_url["https://bop.diba.cat/anunci/4024900/pressupost-cardedeu"]["topic"]
        )

        bad_db = Local(":memory:")
        try:
            migrate(bad_db)

            def bad_fetch(url):
                if "api/rss" in url:
                    return et_rss
                if "api/edictes/ANU1" in url:
                    return b'["unexpected-list"]'
                return bopb_html_p2

            bad_res = collect(bad_db, "cardedeu", bad_fetch, settings=multi_cfg, now=NOW)
            self.assertTrue(any("ANU1" in k for k in bad_res["errors"]))
        finally:
            bad_db.close()

    def test_taxonomy_and_privacy_filter(self):
        self.assertEqual(
            clean_title("PLA D'EDUCACIÓ DEL POUM DE CARDEDEU."),
            "Pla d’educació del POUM de Cardedeu",
        )
        self.assertFalse(is_public("LLISTA PROVISIONAL DE PERSONES ADMESES I EXCLOSES"))
        self.assertFalse(is_public("Llistes de persones admeses i excloses"))
        self.assertFalse(is_public("Llista definitiva de persones excloses"))
        self.assertFalse(is_public("Llista definitiva d’admesos i exclosos"))
        self.assertFalse(is_public("Relació provisional d'aspirants admesos i exclosos"))
        self.assertFalse(is_public("Resultats de la 1a prova del procés selectiu"))
        self.assertFalse(is_public("Resultats de la prova del procés selectiu"))
        self.assertFalse(is_public("Resultats valoració de mèrits"))
        self.assertFalse(is_public("Resultats de l’entrevista del procés selectiu"))
        self.assertFalse(is_public("Convocatòria de proves de la borsa de treball"))
        self.assertFalse(is_public("Convocatòria d’una prova pràctica"))
        self.assertFalse(is_public("Convocatòria de l’entrevista personal"))
        self.assertFalse(is_public("Canvi de titularitat del nínxol 14 del cementiri"))
        self.assertTrue(is_public("Horari d'obertura del cementiri municipal per Tots Sants"))
        self.assertTrue(is_public("Bases reguladores del procés selectiu d'arquitecte/a"))
        self.assertTrue(is_public("Convocatòria del procés selectiu de borsa de treball"))
        self.assertTrue(is_public("Resultats de la consulta pública del POUM"))
        self.assertTrue(is_public("Resultats de la prova esportiva popular"))
        self.assertTrue(is_public("Resultats de l’entrevista oberta al veïnat"))
        self.assertTrue(is_public("Ordenança de gestió dels residus municipals"))
        self.assertFalse(
            classify("Anunci del tauler", "Llista provisional de persones admeses")["public"]
        )
        routed = classify(
            "Aprovació del programa de participació del POUM",
        )
        self.assertEqual(routed["section"], "Urbanisme")
        self.assertIsNone(routed["topic"])
        self.assertIsNone(classify("Una escola prop de la Granada")["topic"])
        self.assertEqual(
            classify("Nou dossier d’interès", approved_topic="L’observatori del torrent")["topic"],
            "L’observatori del torrent",
        )
        self.assertEqual(classify("Pressupostos participatius 2027")["section"], "Participació")
        self.assertEqual(classify("Pressupost participatiu de joves")["section"], "Participació")
        self.assertEqual(
            classify("El ple municipal aprova el pressupost 2027")["section"], "Diners públics"
        )

    def test_publish_is_idempotent_and_safe(self):
        save_meta(self.db, "cardedeu", "https://www.cardedeu.cat/a", "Ajuntament", "noticia")
        record(
            self.db,
            "cardedeu",
            "https://www.cardedeu.cat/a",
            "Aprovació del pressupost 2027",
            "El Ple debat el pressupost municipal per a 2027.",
            "2026-12-16",
            NOW.isoformat(),
        )
        digest = self.db.execute(
            "SELECT digest FROM versions WHERE town='cardedeu' AND url='https://www.cardedeu.cat/a'"
        )[0]["digest"]
        self.db.execute(
            "INSERT INTO summaries VALUES(?,?,?,?,?)",
            "cardedeu",
            digest,
            "test-model",
            NOW.isoformat(),
            Note(
                title="Nota privada",
                summary="Text privat amb dades sensibles que mai no ha de sortir al web públic.",
                evidence="pressupost municipal",
                verify="Revisar",
            ).model_dump_json(),
        )
        with self.assertRaises(ValueError):
            NovetatItem(
                id="12345678",
                title="Data impossible",
                source="Ajuntament",
                sourceUrl="https://www.cardedeu.cat/bad",
                section="Administració",
                published="2026-02-31",
                kind="noticia",
            )
        with self.assertRaises(ValueError):
            Note(
                title="Títol",
                summary="     ",
                evidence="fragment vàlid",
                verify="Verifica",
            )
        normalized = NovetatItem(
            id="12345678",
            title="Avís amb nota en blanc",
            source="Ajuntament",
            sourceUrl="https://www.cardedeu.cat/blank-note",
            section="Administració",
            published="2026-12-16",
            kind="noticia",
            note="   ",
        )
        self.assertIsNone(normalized.note)
        record(
            self.db,
            "cardedeu",
            "https://www.cardedeu.cat/no-meta",
            "Ordenances fiscals",
            "Pàgina sense metadades prèvies",
            "2026-12-16",
            NOW.isoformat(),
        )
        save_meta(
            self.db,
            "cardedeu",
            "https://www.cardedeu.cat/bad-exp",
            "e-Tauler",
            "edicte",
            expires="2026-02-31",
        )
        record(
            self.db,
            "cardedeu",
            "https://www.cardedeu.cat/bad-exp",
            "Edicte amb data de retirada invàlida",
            "Exposició pública municipal.",
            "2026-12-16",
            NOW.isoformat(),
        )
        save_meta(
            self.db,
            "cardedeu",
            "https://bop.diba.cat/anunci/4024641/ordenanca",
            "BOPB",
            "anunci",
        )
        record(
            self.db,
            "cardedeu",
            "https://bop.diba.cat/anunci/4024641/ordenanca",
            "Aprovació definitiva de l’ordenança",
            "Text oficial del BOPB.",
            "2026-12-11",
            NOW.isoformat(),
        )
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp) / "cardedeu"
            (tdir / "edicions").mkdir(parents=True)
            (tdir / "municipi.json").write_text(
                json.dumps(
                    {
                        "name": "Cardedeu",
                        "region": "Vallès",
                        "timezone": "Europe/Madrid",
                        "feeds": [],
                        "manual": [],
                        "corrections": [
                            {
                                "url": "https://bop.diba.cat/anunci/4024641/ordenanca",
                                "title": "Aprovació inicial de l’ordenança (correcció verificada)",
                                "note": "El text signat correspon a l’aprovació inicial.",
                            }
                        ],
                    }
                )
            )
            with (
                patch("pipeline.store.town_dir", return_value=tdir),
                patch("pipeline.editor.town_dir", return_value=tdir),
                patch("pipeline.publish.town_dir", return_value=tdir),
            ):
                changed1, count1 = publish(self.db, "cardedeu", now=NOW)
                first_text = (tdir / "novetats.json").read_text()
                changed2, count2 = publish(
                    self.db, "cardedeu", now=datetime(2026, 12, 18, 8, tzinfo=UTC)
                )
                second_text = (tdir / "novetats.json").read_text()
        self.assertTrue(changed1)
        self.assertFalse(changed2)
        self.assertEqual(count1, 3)
        self.assertEqual(count2, 3)
        self.assertEqual(first_text, second_text)
        self.assertNotIn("Text privat amb dades sensibles", first_text)
        self.assertNotIn("/no-meta", first_text)
        parsed_feed = json.loads(first_text)
        bad_exp_item = next(
            it for it in parsed_feed["items"] if it["sourceUrl"].endswith("/bad-exp")
        )
        self.assertIsNone(bad_exp_item["expires"])
        corrected = next(
            it for it in parsed_feed["items"] if it["sourceUrl"].endswith("/4024641/ordenanca")
        )
        self.assertEqual(
            corrected["title"], "Aprovació inicial de l’ordenança (correcció verificada)"
        )
        self.assertEqual(corrected["note"], "El text signat correspon a l’aprovació inicial.")
        from pipeline.publish import _fit_text

        long_note = _fit_text("paraula " * 60, 320)
        self.assertLessEqual(len(long_note), 320)
        self.assertTrue(long_note.endswith("…"))

    def test_active_deadlines_survive_news_cap(self):
        save_meta(
            self.db,
            "cardedeu",
            "https://tauler.seu-e.cat/detall?idEns=804620002&idEdicte=OPEN1",
            "e-Tauler",
            "edicte",
            expires="2027-01-15",
        )
        record(
            self.db,
            "cardedeu",
            "https://tauler.seu-e.cat/detall?idEns=804620002&idEdicte=OPEN1",
            "Consulta pública antiga però encara oberta",
            "Exposició pública municipal activa.",
            "2026-10-01",
            NOW.isoformat(),
        )
        for i in range(50):
            url = f"https://www.cardedeu.cat/noticia-{i:02d}"
            save_meta(self.db, "cardedeu", url, "Ajuntament", "noticia")
            record(
                self.db,
                "cardedeu",
                url,
                f"Notícia municipal recent {i:02d}",
                "Text informatiu municipal.",
                "2026-12-15",
                NOW.isoformat(),
            )
        items = build_novetats(self.db, "cardedeu", now=NOW)
        urls = {it["sourceUrl"] for it in items}
        self.assertIn("https://tauler.seu-e.cat/detall?idEns=804620002&idEdicte=OPEN1", urls)
        self.assertEqual(len(items), 46)

    def test_history_keeps_latest_topic_for_repeated_source(self):
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp) / "cardedeu"
            (tdir / "edicions").mkdir(parents=True)
            shared_url = "https://www.cardedeu.cat/doc-compartit"
            for key, dt, issue_topics in (
                ("2026-11", "2026-11-15", ("Tema antic",)),
                ("2026-12", "2026-12-15", ("Tema recent principal", "Tema recent secundari")),
            ):
                (tdir / "edicions" / f"{key}.json").write_text(
                    json.dumps(
                        {
                            "date": dt,
                            "number": "01",
                            "title": "Edició",
                            "pilot": False,
                            "pdf": None,
                            "articles": [
                                {
                                    "slug": f"a-{idx}",
                                    "title": "A",
                                    "topic": topic,
                                    "section": "Administració",
                                    "summary": "S",
                                    "paragraphs": ["P"],
                                    "follow": "F",
                                    "sources": [{"label": "Doc", "url": shared_url}],
                                    "art": None,
                                }
                                for idx, topic in enumerate(issue_topics)
                            ],
                        }
                    )
                )
            with patch("pipeline.editor.town_dir", return_value=tdir):
                known, topics = history("cardedeu")
        self.assertEqual(known[shared_url], ("2026-12-15", "Tema recent principal"))
        self.assertEqual(topics, ("Tema antic", "Tema recent principal", "Tema recent secundari"))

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
        with self.assertRaises(ValueError):
            newsletter("cardedeu", "2026-12", "https://:secret@example.org")

    def test_official_image_extraction_and_copyright_filter(self):
        rss = b"""<rss><channel><item>
        <link>https://www.cardedeu.cat/actualitat/noticies/parc.html</link>
        <enclosure url="https://www.cardedeu.cat/media/repository/imatges/parc.jpg" type="image/jpeg" />
        </item></channel></rss>"""
        encs = feed_enclosures(rss, "https://www.cardedeu.cat/rss/11")
        self.assertEqual(
            encs["https://www.cardedeu.cat/actualitat/noticies/parc.html"],
            "https://www.cardedeu.cat/media/repository/imatges/parc.jpg",
        )

        page_ok = (
            b'<html><head><meta property="og:image" content="https://www.cardedeu.cat/media/repository/imatges/parc.jpg"></head>'
            b'<body><main><h1>Parc</h1><img src="/media/repository/imatges/parc.jpg" alt="Vista del parc municipal"></main></body></html>'
        )
        img, alt = article_image(
            page_ok,
            "https://www.cardedeu.cat/actualitat/noticies/parc.html",
            enclosure="https://www.cardedeu.cat/media/repository/imatges/parc.jpg",
        )
        self.assertEqual(img, "https://www.cardedeu.cat/media/repository/imatges/parc.jpg")
        self.assertEqual(alt, "Vista del parc municipal")

        page_copyright = (
            b'<html><head><meta property="og:image" content="https://www.cardedeu.cat/media/repository/imatges/parc.jpg"></head>'
            b'<body><main><img src="/media/repository/imatges/parc.jpg" alt="Foto \xc2\xa9 Autor Extern"></main></body></html>'
        )
        self.assertEqual(
            article_image(
                page_copyright,
                "https://www.cardedeu.cat/actualitat/noticies/parc.html",
                enclosure="https://www.cardedeu.cat/media/repository/imatges/parc.jpg",
            ),
            (None, None),
        )
        self.assertIsNone(
            is_reusable_image(
                "https://other.example/foto.jpg",
                "Foto",
                "https://www.cardedeu.cat/actualitat/noticies/parc.html",
            )
        )
        self.assertIsNone(
            is_reusable_image(
                "https://www.cardedeu.cat/media/foto.jpg",
                "Autor https://flickr.com/foto",
                "https://www.cardedeu.cat/actualitat/noticies/parc.html",
            )
        )
        self.assertIsNone(
            is_reusable_image(
                "https://www.cardedeu.cat/media/logo-ajuntament.png",
                "Logo",
                "https://www.cardedeu.cat/actualitat/noticies/parc.html",
            )
        )

    def test_publish_includes_reusable_official_image_and_clears_removed(self):
        url = "https://www.cardedeu.cat/actualitat/noticies/obres-parc.html"
        save_meta(self.db, "cardedeu", url, "Ajuntament", "noticia")
        save_media(
            self.db,
            "cardedeu",
            url,
            "https://www.cardedeu.cat/media/repository/imatges/obres.jpeg",
            "Obres al parc",
        )
        record(
            self.db,
            "cardedeu",
            url,
            "Obres de millora al parc",
            "Actuacions d'arranjament al parc del municipi.",
            "2026-12-16",
            NOW.isoformat(),
        )
        items = build_novetats(self.db, "cardedeu", now=NOW)
        self.assertEqual(
            items[0]["image"], "https://www.cardedeu.cat/media/repository/imatges/obres.jpeg"
        )
        self.assertEqual(items[0]["imageAlt"], "Obres al parc")

        save_media(self.db, "cardedeu", url, None, None)
        items_after = build_novetats(self.db, "cardedeu", now=NOW)
        self.assertIsNone(items_after[0]["image"])
        self.assertIsNone(items_after[0]["imageAlt"])

        orphan = NovetatItem(
            id="12345678",
            title="Notícia sense foto",
            source="Ajuntament",
            sourceUrl=url,
            section="Administració",
            published="2026-12-16",
            kind="noticia",
            image=None,
            imageAlt="Text orfe",
        )
        self.assertIsNone(orphan.imageAlt)

    def test_llm_router_orders_providers_and_falls_back(self):
        env = {
            "GEMINI_API_KEY": "g-key",
            "OPENROUTER_API_KEY": "or-key",
            "AI_TOKEN": "cf-key",
            "CF_ACCOUNT_ID": "acc",
        }
        cands = configured_candidates(env)
        self.assertEqual(cands[0], ("gemini", "gemini-4-hydrogen"))
        self.assertEqual(cands[1], ("gemini", "gemini-3.8-flash"))
        self.assertIn(("openrouter", "z-ai/glm-5.3:free"), cands)
        self.assertIn(("cloudflare", "@cf/qwen/qwen3.8-27b"), cands)

        seen_models = []

        def fake_caller(provider, model, _sys, _usr, _schema):
            seen_models.append((provider, model))
            if model == "gemini-4-hydrogen":
                raise ValueError("quota")
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "title": "Ple extraordinari",
                                    "summary": "El Ple debat el pressupost municipal.",
                                    "evidence": "El ple es reuneix el dia 22",
                                    "verify": "Confirmar acta oficial",
                                }
                            )
                        }
                    }
                ]
            }

        res = complete_json("sys", "usr", Note, env=env, caller=fake_caller)
        self.assertEqual(res.provider, "gemini")
        self.assertEqual(res.model, "gemini-3.8-flash")
        self.assertEqual(len(res.tried), 1)
        self.assertEqual(
            seen_models, [("gemini", "gemini-4-hydrogen"), ("gemini", "gemini-3.8-flash")]
        )

        with self.assertRaises(RuntimeError):
            complete_json("sys", "usr", Note, env={})

    def test_compose_edition_verifies_sources_privacy_and_images(self):
        url_ok = "https://www.cardedeu.cat/actualitat/noticies/poum-taller.html"
        url_priv = "https://tauler.seu-e.cat/detall?idEns=804620002&idEdicte=PRIV1"
        save_meta(self.db, "cardedeu", url_ok, "Ajuntament", "noticia")
        save_media(
            self.db,
            "cardedeu",
            url_ok,
            "https://www.cardedeu.cat/media/repository/imatges/poum.jpg",
            "Taller obert del POUM",
        )
        record(
            self.db,
            "cardedeu",
            url_ok,
            "Tallers oberts del nou POUM de Cardedeu",
            "L'Ajuntament obre els tallers participatius del POUM durant el gener.",
            "2027-01-12",
            "2027-01-12T10:00:00+00:00",
        )
        save_meta(self.db, "cardedeu", url_priv, "e-Tauler", "edicte")
        record(
            self.db,
            "cardedeu",
            url_priv,
            "Llista definitiva d'admesos i exclosos del procés selectiu",
            "Aspirants admesos amb DNI anonimitzat.",
            "2027-01-14",
            "2027-01-14T10:00:00+00:00",
        )

        sent_payloads = []

        def fake_caller(_provider, _model, _sys, user_content, _schema):
            sent_payloads.append(json.loads(user_content))
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "title": "El gener del POUM",
                                    "articles": [
                                        {
                                            "slug": "tallers-poum",
                                            "section": "Urbanisme",
                                            "topic": "El nou POUM",
                                            "title": "Comencen els tallers del nou POUM",
                                            "summary": "El veïnat pot participar en les sessions de gener sobre el nou pla urbanístic.",
                                            "paragraphs": [
                                                "L'Ajuntament ha obert el calendari de tallers del nou POUM.",
                                                "Les sessions recullen aportacions sobre equipaments i espais oberts.",
                                            ],
                                            "follow": "Caldrà comprovar el calendari de retorn de propostes.",
                                            "sources": [
                                                {"label": "Avís municipal", "url": url_ok},
                                                {
                                                    "label": "URL inventada",
                                                    "url": "https://fake.example/inventada",
                                                },
                                            ],
                                        },
                                        {
                                            "slug": "article-inventat",
                                            "section": "Administració",
                                            "topic": "Inventat",
                                            "title": "Article sense font real",
                                            "summary": "Aquest article només cita una URL inventada.",
                                            "paragraphs": ["No s'ha de publicar mai."],
                                            "follow": "Descartar.",
                                            "sources": [
                                                {
                                                    "label": "Falsa",
                                                    "url": "https://fake.example/no-existeix",
                                                }
                                            ],
                                        },
                                    ],
                                }
                            )
                        }
                    }
                ]
            }

        with TemporaryDirectory() as tmp:
            tdir = Path(tmp) / "cardedeu"
            (tdir / "edicions").mkdir(parents=True)
            (tdir / "municipi.json").write_text(
                (ROOT / "municipis/cardedeu/municipi.json").read_text()
            )
            (tdir / "edicions/2026-12.json").write_text(
                (ROOT / "municipis/cardedeu/edicions/2026-12.json").read_text()
            )
            var_dir = Path(tmp) / "var"
            with (
                patch("pipeline.editor.town_dir", return_value=tdir),
                patch("pipeline.store.town_dir", return_value=tdir),
                patch("pipeline.editor.VAR", var_dir),
                patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"}, clear=True),
            ):
                edition, outcome, target = compose_edition(
                    self.db,
                    "cardedeu",
                    "2027-01",
                    caller=fake_caller,
                    now=datetime(2027, 2, 1, 8, tzinfo=UTC),
                )
                self.assertEqual(outcome.model, "gemini-4-hydrogen")
                self.assertEqual(edition["number"], "01")
                self.assertEqual(edition["date"], "2027-01-31")
                self.assertFalse(edition["pilot"])
                self.assertEqual(len(edition["articles"]), 1)
                art = edition["articles"][0]
                self.assertEqual([s["url"] for s in art["sources"]], [url_ok])
                self.assertEqual(
                    art["image"], "https://www.cardedeu.cat/media/repository/imatges/poum.jpg"
                )
                self.assertEqual(art["imageCredit"], "Ajuntament de Cardedeu")
                self.assertEqual(target, var_dir / "private/cardedeu/legacy/2027-01.json")
                self.assertTrue(target.is_file())
                self.assertFalse((tdir / "edicions/2027-01.json").exists())
                with self.assertRaises(RuntimeError):
                    compose_edition(self.db, "cardedeu", "2026-12", force=True)
                self.assertEqual(
                    (tdir / "edicions/2026-12.json").read_bytes(),
                    (ROOT / "municipis/cardedeu/edicions/2026-12.json").read_bytes(),
                )
                sidecar = target.with_suffix(".pr.md")
                self.assertTrue(sidecar.is_file())
                self.assertEqual(sidecar.stat().st_mode & 0o777, 0o600)
                self.assertEqual(target.parent.stat().st_mode & 0o777, 0o700)
                self.assertFalse((var_dir / "cardedeu" / "2027-01.pr.md").exists())
                sent_urls = {d["url"] for d in sent_payloads[0]["documents"]}
                self.assertEqual(sent_urls, {url_ok})
                with self.assertRaises(FileExistsError):
                    compose_edition(
                        self.db,
                        "cardedeu",
                        "2027-01",
                        caller=fake_caller,
                        now=datetime(2027, 2, 1, 8, tzinfo=UTC),
                    )
                forced_edition, _, _ = compose_edition(
                    self.db,
                    "cardedeu",
                    "2027-01",
                    caller=fake_caller,
                    force=True,
                    now=datetime(2027, 2, 1, 8, tzinfo=UTC),
                )
                self.assertEqual(forced_edition["number"], "01")

    def test_round1_review_hardening_cases(self):
        dup_img_html = (
            b"<html><body><main>"
            b'<img src="/media/repository/imatges/foto.jpg" alt="">'
            b'<figure><img src="/media/repository/imatges/foto.jpg" alt="Vista">'
            b"<figcaption>Foto amb drets d'autor de tercers</figcaption></figure>"
            b"</main></body></html>"
        )
        self.assertEqual(
            article_image(dup_img_html, "https://www.cardedeu.cat/actualitat/noticies/demo.html"),
            (None, None),
        )

        long_url = "https://www.cardedeu.cat/media/" + ("a" * 490) + ".jpg"
        self.assertIsNone(
            is_reusable_image(
                long_url, "Foto", "https://www.cardedeu.cat/actualitat/noticies/a.html"
            )
        )

        with self.assertRaises(RuntimeError):
            configured_candidates({"AI_PROVIDER": "desconegut", "GEMINI_API_KEY": "k"})
        with self.assertRaises(RuntimeError):
            configured_candidates({"AI_MODEL": "@cf/qwen/qwen3.8-27b", "GEMINI_API_KEY": "k"})

        bad_calls = 0

        def bad_json_caller(_p, _m, _s, _u, _sc):
            nonlocal bad_calls
            bad_calls += 1
            return {"choices": [None]}

        with self.assertRaises(LLMFormatError):
            complete_json(
                "sys",
                "usr",
                Note,
                env={"GEMINI_API_KEY": "k"},
                caller=bad_json_caller,
            )
        self.assertEqual(bad_calls, 3)

        attempts = 0

        def limit_two():
            nonlocal attempts
            attempts += 1
            return attempts <= 2

        with self.assertRaises(LLMQuotaExceeded):
            complete_json(
                "sys",
                "usr",
                Note,
                env={"GEMINI_API_KEY": "k"},
                caller=bad_json_caller,
                before_call=limit_two,
            )
        self.assertEqual(attempts, 3)

        url = "https://www.cardedeu.cat/actualitat/noticies/editada.html"
        save_meta(self.db, "cardedeu", url, "Ajuntament", "noticia")
        record(
            self.db,
            "cardedeu",
            url,
            "Pla de mobilitat municipal",
            "Versió publicada al gener de 2027 sobre mobilitat.",
            "2027-01-10",
            "2027-01-10T10:00:00+00:00",
        )
        record(
            self.db,
            "cardedeu",
            url,
            "Pla de mobilitat municipal",
            "Versió revisada al febrer de 2027 amb annex nou.",
            "2027-01-10",
            "2027-02-02T10:00:00+00:00",
        )

        def single_article_caller(_p, _m, _s, usr, _sc):
            docs = json.loads(usr)["documents"]
            self.assertEqual([d["url"] for d in docs], [url])
            self.assertIn("gener de 2027", docs[0]["excerpt"])
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "title": "Mobilitat al gener",
                                    "articles": [
                                        {
                                            "slug": "proposta-de-nomenament",
                                            "section": "Mobilitat",
                                            "topic": "Mobilitat",
                                            "title": "Canvis al pla de mobilitat",
                                            "summary": "Resum públic verificat sobre els canvis al pla de mobilitat.",
                                            "paragraphs": ["Explicació clara per al veïnat."],
                                            "follow": "Seguiment previst al ple vinent.",
                                            "sources": [
                                                {
                                                    "label": "Llista definitiva d'admesos i exclosos",
                                                    "url": url,
                                                }
                                            ],
                                        }
                                    ],
                                }
                            )
                        }
                    }
                ]
            }

        with TemporaryDirectory() as tmp:
            tdir = Path(tmp) / "cardedeu"
            (tdir / "edicions").mkdir(parents=True)
            (tdir / "municipi.json").write_text(
                (ROOT / "municipis/cardedeu/municipi.json").read_text()
            )
            with (
                patch("pipeline.editor.town_dir", return_value=tdir),
                patch("pipeline.store.town_dir", return_value=tdir),
                patch("pipeline.editor.VAR", Path(tmp) / "var"),
                patch.dict("os.environ", {"GEMINI_API_KEY": "k"}, clear=True),
            ):
                ed, _, _ = compose_edition(
                    self.db,
                    "cardedeu",
                    "2027-01",
                    caller=single_article_caller,
                    now=datetime(2027, 2, 3, 8, tzinfo=UTC),
                )
        self.assertEqual(ed["articles"][0]["slug"], "canvis-al-pla-de-mobilitat")
        self.assertEqual(ed["articles"][0]["sources"][0]["label"], "Pla de mobilitat municipal")

    def test_enrich_caps_per_row_attempts_and_quarantines_without_starvation(self):
        bad_url = "https://www.cardedeu.cat/actualitat/noticies/mal-format.html"
        good_url = "https://www.cardedeu.cat/actualitat/noticies/bon-format.html"
        record(
            self.db,
            "cardedeu",
            good_url,
            "Nova pista esportiva",
            "L'Ajuntament obre una nova pista esportiva municipal al barri nord.",
            "2026-12-10",
            "2026-12-10T10:00:00+00:00",
        )
        record(
            self.db,
            "cardedeu",
            bad_url,
            "Document mal formatat",
            "Text oficial que sempre provoca JSON invàlid al model.",
            "2026-12-11",
            "2026-12-11T10:00:00+00:00",
        )

        calls = []

        def fake_call_provider(provider, model, _sys, user_content, _schema, **_kw):
            calls.append((provider, model))
            doc = json.loads(user_content)
            if doc["title"] == "Document mal formatat":
                return {"choices": [{"message": {"content": "not json"}}]}
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "title": "Nova pista esportiva municipal",
                                    "section": "Infància",
                                    "topic": "Esport",
                                    "summary": "Nova pista esportiva oberta al barri nord.",
                                    "evidence": "nova pista esportiva municipal",
                                    "verify": "Horaris d'obertura pendents.",
                                }
                            )
                        }
                    }
                ]
            }

        env = {
            "GEMINI_API_KEY": "g",
            "OPENROUTER_API_KEY": "o",
            "AI_TOKEN": "c",
            "CF_ACCOUNT_ID": "acc",
        }
        with (
            patch.dict("os.environ", env, clear=True),
            patch("pipeline.llm._call_provider", side_effect=fake_call_provider),
            self.assertRaises(ValueError),
        ):
            enrich(self.db, "cardedeu")

        self.assertEqual(len(calls), 4)
        self.assertEqual([p for p, _ in calls[:3]], ["gemini", "openrouter", "cloudflare"])
        self.assertEqual(
            len(self.db.execute("SELECT * FROM rejected_notes WHERE town='cardedeu'")), 1
        )
        self.assertEqual(len(self.db.execute("SELECT * FROM summaries WHERE town='cardedeu'")), 1)
        usage = self.db.execute("SELECT attempts FROM quota")[0]["attempts"]
        self.assertEqual(usage, 4)
