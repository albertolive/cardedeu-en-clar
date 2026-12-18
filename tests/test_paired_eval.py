import contextlib
import hashlib
import importlib.util
import io
import tempfile
import unittest
from pathlib import Path

from pipeline import paired_eval as lab
from pipeline.transcript_score import evaluate, normalise


class Paired(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.run = self.root / "trial"
        self.data = {
            "id": "test",
            "setting": {"place": "Exampletown", "timezone": "Europe/Dublin", "language": "en"},
            "config": "local/locked",
            "clearance": "synthetic",
            "reference_by": "human",
            "sources": [
                {
                    "id": "s1",
                    "kind": "record",
                    "locator": "p.1",
                    "text": "The proposal was rejected.",
                },
                {
                    "id": "s2",
                    "kind": "transcript",
                    "locator": "00:20",
                    "text": "Time was short.",
                    "window": {"start_s": 20, "end_s": 30, "turn_id": "sitting-1"},
                },
            ],
            "reference": [{"id": "r", "kind": "decision", "check": "Rejected", "locator": "p.1"}],
        }

    def start(self):
        return lab.prepare(lab.Case.model_validate(self.data), self.run, "Use only cited sources.")

    def candidates(self, digest, candidate_kind="context", candidate_source="s2"):
        outputs = []
        for i, arm in enumerate(lab.ARMS):
            f = self.root / (arm + "-output.json")
            packet = lab.read(self.run / (arm + ".json"))
            claim = {
                "text": "Rejected." if not i else "Time was short.",
                "kind": "decision" if not i else candidate_kind,
                "cites": [
                    {
                        "source": "s1" if not i else candidate_source,
                        "quote": "was rejected" if not i else "Time was short.",
                    }
                ],
            }
            lab.write(
                f,
                {
                    "packet_sha256": packet["packet_sha256"],
                    "actual_config": packet["config"],
                    "latency_s": None,
                    "direct_cost_eur": None,
                    "claims": [claim],
                },
            )
            outputs.append(f)
        lab.blind(self.run, outputs, digest)
        file = self.root / "reviewer.json"
        blank = lab.read(self.run / "review/blank.json")
        packet = lab.read(self.run / "review/packet.json")
        self.assertNotIn("order", packet)
        blank.update(reviewer="human", labels_were_hidden=True)
        for label, claims in packet["candidates"].items():
            decision = claims[0]["text"] == "Rejected."
            blank["marks"][label] = [
                {
                    "status": "supported",
                    "covers": ["r"] if decision else [],
                    "critical": "none",
                    "note": "inspected",
                }
            ]
        lab.write(file, blank)
        return file

    def test_paired_cli_and_suite(self):
        source, prompt = self.root / "case.json", self.root / "prompt"
        lab.write(source, self.data)
        prompt.write_text("Use only cited sources.")
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            lab.main(["prepare", str(source), str(self.run), "--prompt", str(prompt)])
        baseline, extended = (lab.read(self.run / (arm + ".json")) for arm in lab.ARMS)
        self.assertEqual(baseline["sources"], extended["sources"][:1])
        self.assertEqual(extended["setting"], self.data["setting"])
        self.assertNotIn("reference", extended)
        self.assertEqual(extended["sources"][1]["window"]["turn_id"], "sitting-1")
        self.assertEqual((self.run / "documents.json").stat().st_mode & 0o777, 0o600)
        file = self.candidates(stdout.getvalue().strip())
        grade = lab.Grade.model_validate(lab.read(file))
        result = lab.score(self.run, grade)
        self.assertEqual(result["lost_previously_covered"], 1)
        self.assertIsNone(result["metrics"]["plus"]["review_minutes"])
        self.assertNotIn("Rejected", str(result))
        self.assertEqual(result["decision"], "inconclusive_single_case")
        self.assertEqual(lab.suite([(self.run, file)])["cases_losing_coverage"], 1)
        with self.assertRaises(ValueError):
            lab.suite([(self.run, file), (self.run, file)])
        # A critical failure stays a veto even when another claim was good.
        label = "XY"[lab.read(self.run / "key.json")["order"].index("plus")]
        grade.marks[label][0].status = "unsupported"
        grade.marks[label][0].critical = "negation"
        self.assertEqual(lab.score(self.run, grade)["decision"], "block_candidate")
        grade.marks[label] = []
        with self.assertRaises(ValueError):
            lab.score(self.run, grade)

    def test_blind_assignment_is_bound_to_the_review(self):
        file = self.candidates(self.start())
        key = lab.read(self.run / "key.json")
        key["order"].reverse()
        lab.write(self.run / "key.json", key)
        with self.assertRaises(ValueError):
            lab.score(self.run, lab.Grade.model_validate(lab.read(file)))

    def test_speech_cannot_establish_adoption(self):
        file = self.candidates(self.start(), candidate_kind="decision")
        with self.assertRaises(ValueError):
            lab.score(self.run, lab.Grade.model_validate(lab.read(file)))

    def test_quote_must_be_in_its_source(self):
        file = self.candidates(self.start(), candidate_source="s1")
        with self.assertRaises(ValueError):
            lab.score(self.run, lab.Grade.model_validate(lab.read(file)))

    def test_registered_source_and_reference_cannot_silently_change(self):
        digest = self.start()
        p = self.run / "registration.json"
        state = lab.read(p)
        state["case"]["reference"][0]["check"] = "post-hoc"
        lab.write(p, state)
        with self.assertRaises(ValueError):
            lab.blind(self.run, [], digest)

    def test_mismatch_and_unreviewed_rejections(self):
        self.start()
        p = self.run / "plus.json"
        state = lab.read(p)
        state["prompt"] = "different"
        lab.write(p, state)
        with self.assertRaises(ValueError):
            lab.registration(self.run)
        self.data["sources"] = self.data["sources"][:1]
        with self.assertRaises(ValueError):
            lab.Case.model_validate(self.data)

    def test_no_writing_into_git_or_symlink(self):
        (self.root / ".git").touch()
        with self.assertRaises(ValueError):
            self.start()
        (self.root / ".git").unlink()
        base = self.root / "d"
        base.mkdir()
        (self.root / "link").symlink_to(base)
        with self.assertRaises(ValueError):
            lab.safe_directory(self.root / "link" / "new", create=True)


class TranscriptScoring(unittest.TestCase):
    def test_normalisation_preserves_negation_and_digits(self):
        self.assertEqual(normalise("SÍ! no, 15."), "sí no 15")

    @unittest.skipUnless(importlib.util.find_spec("jiwer"), "optional local ASR metrics")
    def test_real_metric_and_unpaired_inputs(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name)
            digest = hashlib.sha256(b"same WAV").hexdigest()
            for filename, text in [("A", "not done"), ("B", "done")]:
                lab.write(
                    path / filename,
                    {
                        "format_version": 1,
                        "model_sha256": hashlib.sha256(filename.encode()).hexdigest(),
                        "source": "recording 1",
                        "clip_offset_ms": 0,
                        "duration_s": 1.0,
                        "settings": {"language": "en"},
                        "versions": {},
                        "audio_sha256": digest,
                        "status": "unverified",
                        "segments": [{"text": text}],
                    },
                )
            manifest = path / "pairs.json"
            row = {
                "reference": "not done",
                "baseline_model_sha256": hashlib.sha256(b"A").hexdigest(),
                "candidate_model_sha256": hashlib.sha256(b"B").hexdigest(),
                "reference_locator": "human ref 1",
                "audio_sha256": digest,
                "baseline": "A",
                "candidate": "B",
            }
            lab.write(manifest, [row])
            result = evaluate(manifest)
            self.assertEqual(result["baseline"]["wer"], 0)
            self.assertEqual(result["candidate"]["deletions"], 1)
            self.assertEqual(result["candidate"]["wer"], 0.5)
            row["audio_sha256"] = "other WAV"
            lab.write(manifest, [row])
            with self.assertRaises(ValueError):
                evaluate(manifest)
