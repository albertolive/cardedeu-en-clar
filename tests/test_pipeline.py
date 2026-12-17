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
    collect,
    extract_pdf,
    feed,
    iso_dmy,
    link,
    parse_bopb_search,
    parse_etauler_rss,
    record,
    save_meta,
)
from pipeline.editor import Note, enrich, history, newsletter, parse_ai_payload, report, reserve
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
        items = build_novetats(self.db, "cardedeu", now=NOW)
        self.assertEqual(len(items), 3)
        by_url = {it["sourceUrl"]: it for it in items}
        et_item = next(it for it in items if it["source"] == "e-Tauler")
        self.assertEqual(et_item["expires"], "2027-01-27")
        self.assertEqual(et_item["topic"], "Gestió dels residus")
        self.assertEqual(
            by_url["https://bop.diba.cat/anunci/4024848/poum-cardedeu"]["topic"], "El nou POUM"
        )
        self.assertEqual(
            by_url["https://bop.diba.cat/anunci/4024900/pressupost-cardedeu"]["topic"],
            "Pressupost municipal",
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
            existing_topics=("El nou POUM", "Gestió dels residus"),
        )
        self.assertEqual(routed["section"], "Urbanisme")
        self.assertEqual(routed["topic"], "El nou POUM")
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
