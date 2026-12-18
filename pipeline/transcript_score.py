"""Paired word error rate (WER) over reviewed local references; no audio or text in the output."""

import argparse
import json
import re
import unicodedata
from pathlib import Path

from .paired_eval import read


def normalise(text):
    return " ".join(
        "".join(
            " " if unicodedata.category(c)[0] in {"P", "S"} else c
            for c in unicodedata.normalize("NFC", text).casefold()
        ).split()
    )


def evaluate(manifest):
    from jiwer import process_words  # optional, used only inside this experiment

    manifest = manifest.resolve()
    rows = read(manifest)
    if not isinstance(rows, list) or not rows:
        raise ValueError
    refs, left, right, hashes = [], [], [], set()
    experiment = None
    for row in rows:
        ref = normalise(row["reference"])
        digest = row["audio_sha256"]
        if not ref or digest in hashes or not row["reference_locator"].strip():
            raise ValueError
        model_pair = (row["baseline_model_sha256"], row["candidate_model_sha256"])
        if (
            not all(re.fullmatch(r"[0-9a-f]{64}", h) for h in (digest, *model_pair))
            or model_pair[0] == model_pair[1]
        ):
            raise ValueError("missing or identical model fingerprints")
        if (manifest.parent / row["baseline"]).samefile(manifest.parent / row["candidate"]):
            raise ValueError("repeated output")
        same = None
        hashes.add(digest)
        refs.append(ref)
        for arm, texts in (("baseline", left), ("candidate", right)):
            output = read(manifest.parent / row[arm])
            if output["audio_sha256"] != digest or output["format_version"] != 1:
                raise ValueError("unpaired source")
            identity = (model_pair, output["settings"], output["versions"])
            if experiment is not None and experiment != identity:
                raise ValueError("models, decoder configuration or dependencies changed")
            experiment = identity
            metadata = (output["source"], output["clip_offset_ms"], output["duration_s"])
            if same is not None and same != metadata:
                raise ValueError("recording window changed")
            same = metadata
            if output["model_sha256"] != row[arm + "_model_sha256"]:
                raise ValueError("wrong model")
            if (output["status"] == "empty") != (not output["segments"]):
                raise ValueError("inconsistent empty decode")
            if output["status"] not in {"unverified", "empty"}:
                raise ValueError("missing transcription")
            texts.append(normalise(" ".join(s["text"] for s in output["segments"])))
    output = {"recordings": len(rows), "reference_words": sum(len(x.split()) for x in refs)}
    for arm, texts in (("baseline", left), ("candidate", right)):
        value = process_words(refs, texts)
        output[arm] = {
            "insertions": value.insertions,
            "deletions": value.deletions,
            "substitutions": value.substitutions,
            "wer": value.wer,
        }
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pairs", type=Path)
    try:
        print(json.dumps(evaluate(parser.parse_args().pairs), indent=2))
    except (OSError, KeyError, TypeError, ValueError, ImportError, AttributeError):
        parser.exit(2, "Unverified pair(s), input or missing optional jiwer dependency.\n")


if __name__ == "__main__":
    main()
