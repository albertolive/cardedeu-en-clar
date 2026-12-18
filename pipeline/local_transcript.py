"""Transcribe cleared local PCM WAV files, privately and offline. No downloader or voice identification."""

import argparse
import hashlib
import json
import logging
import time
import wave
from importlib.metadata import version
from pathlib import Path


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--wav", type=Path, required=True, help="authorised, pre-cut mono 16 kHz PCM WAV"
    )
    cli.add_argument(
        "--model", type=Path, required=True, help="preinstalled CTranslate2 model directory"
    )
    cli.add_argument("--language", required=True, help="BCP/Whisper language code, e.g. ca or es")
    cli.add_argument("--origin", required=True, help="private citation locator for this recording")
    cli.add_argument("--offset-ms", default=0, type=int, help="start of this clip in the original")
    cli.add_argument("--output", type=Path, required=True, help="NEW private directory outside Git")
    cli.add_argument(
        "--clearance",
        required=True,
        help="basis for lawful local processing, not a licence detector",
    )
    args = cli.parse_args(argv)
    # Imports here keep ASR optional: the editorial pipeline/CI do not load a model.
    from .paired_eval import safe_directory, write

    try:
        if not (
            args.model.is_dir()
            and all(
                (args.model / name).is_file()
                for name in ("tokenizer.json", "model.bin", "config.json")
            )
            and args.clearance.strip()
            and args.origin.strip()
            and args.language.strip()
            and args.offset_ms >= 0
        ):
            raise ValueError
        with wave.open(str(args.wav), "rb") as wav:
            if (wav.getnchannels(), wav.getframerate(), wav.getsampwidth(), wav.getcomptype()) != (
                1,
                16_000,
                2,
                "NONE",
            ) or not wav.getnframes():
                raise ValueError
            duration = wav.getnframes() / wav.getframerate()
        from faster_whisper import WhisperModel

        logging.getLogger("faster_whisper").setLevel(logging.ERROR)
        out = safe_directory(args.output, create=True)
        started = time.monotonic()
        model = WhisperModel(
            str(args.model.resolve()),
            device="cpu",
            compute_type="int8",
            cpu_threads=2,
            num_workers=1,
            local_files_only=True,
        )
        settings = {
            "language": args.language,
            "temperature": 0.0,
            "beam_size": 1,
            "best_of": 1,
            "task": "transcribe",
            "vad_filter": False,
            "condition_on_previous_text": False,
            "word_timestamps": False,
        }
        if args.language not in model.supported_languages:
            raise ValueError("unsupported language for this model")
        segments, info = model.transcribe(str(args.wav), **settings)
        if info.language != args.language:
            raise ValueError("decoder language mismatch")
        rows = []
        for segment in segments:
            start = max(0, segment.start)
            end = min(segment.end, duration)
            if segment.text.strip() and start < end:
                rows.append(
                    {
                        "start_ms": args.offset_ms + round(1000 * start),
                        "end_ms": args.offset_ms + round(1000 * end),
                        "text": segment.text.strip(),
                    }
                )
        elapsed = time.monotonic() - started
        with args.wav.open("rb") as f:
            audio_hash = hashlib.file_digest(f, "sha256").hexdigest()
        assets = {}
        for name in ("model.bin", "tokenizer.json", "config.json"):
            with (args.model / name).open("rb") as f:
                assets[name] = hashlib.file_digest(f, "sha256").hexdigest()
        write(
            out / "segments.json",
            {
                "format_version": 1,
                "status": "unverified" if rows else "empty",
                "source": args.origin,
                "clearance": args.clearance,
                "audio_sha256": audio_hash,
                "model_folder": args.model.name,
                "model_sha256": assets["model.bin"],
                "assets_sha256": assets,
                "versions": {k: version(k) for k in ("faster-whisper", "ctranslate2", "av")},
                "settings": settings,
                "clip_offset_ms": args.offset_ms,
                "duration_s": duration,
                "elapsed_s": elapsed,
                "segments": rows,
            },
        )
        print(
            json.dumps(
                {
                    "segments": len(rows),
                    "duration_s": duration,
                    "elapsed_s": round(elapsed, 2),
                    "status": "unverified" if rows else "empty",
                }
            )
        )
        if not rows:
            return 3
    except (ImportError, OSError, ValueError, RuntimeError, wave.Error, EOFError):
        cli.exit(
            2,
            "No verified local run. Check PCM format, installed local model, extras and private directory.\n",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
