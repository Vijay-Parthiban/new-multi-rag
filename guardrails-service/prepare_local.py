"""Prepare a host Python environment for guardrails-service.

The Dockerfile runs the same model download and source patches at image build time.
When the service runs directly from source via ``scripts/dev.sh guardrails-service``,
this script applies them to the local ``.venv`` instead. Every step is idempotent.
"""

from __future__ import annotations

import importlib
import pathlib
import subprocess
import sys


def _ensure_spacy_model() -> None:
    import spacy.util

    if spacy.util.is_package("en_core_web_sm"):
        return
    print("Downloading spacy model en_core_web_sm...")
    subprocess.run(
        [sys.executable, "-m", "spacy", "download", "en_core_web_sm"],
        check=True,
    )


def _patch_presidio() -> None:
    import presidio_analyzer

    conf = pathlib.Path(presidio_analyzer.__file__).parent / "conf" / "default.yaml"
    text = conf.read_text(encoding="utf-8")
    if "model_name: en_core_web_sm" in text:
        return
    if "model_name: en_core_web_lg" not in text:
        raise SystemExit(
            "presidio default.yaml no longer pins en_core_web_lg; update prepare_local.py"
        )
    conf.write_text(
        text.replace("model_name: en_core_web_lg", "model_name: en_core_web_sm"),
        encoding="utf-8",
    )
    print("presidio now uses en_core_web_sm")


def _patch_nemo() -> None:
    import nemoguardrails

    actions = (
        pathlib.Path(nemoguardrails.__file__).parent
        / "library"
        / "sensitive_data_detection"
        / "actions.py"
    )
    text = actions.read_text(encoding="utf-8")
    if (
        'is_package("en_core_web_sm")' in text
        and '"model_name": "en_core_web_sm"' in text
    ):
        return
    for old, new in (
        ('is_package("en_core_web_lg")', 'is_package("en_core_web_sm")'),
        ('"model_name": "en_core_web_lg"', '"model_name": "en_core_web_sm"'),
    ):
        if old not in text:
            raise SystemExit(
                "nemoguardrails sensitive_data_detection no longer contains "
                f"{old}; update prepare_local.py"
            )
        text = text.replace(old, new)
    actions.write_text(text, encoding="utf-8")
    print("nemoguardrails sensitive data rail now uses en_core_web_sm")


def _ensure_nltk_data() -> None:
    import nltk

    for package in ("punkt", "punkt_tab"):
        try:
            nltk.data.find(f"tokenizers/{package}")
        except LookupError:
            print(f"Downloading nltk data {package}...")
            nltk.download(package, quiet=True)


def _ensure_guardrailsrc() -> None:
    path = pathlib.Path.home() / ".guardrailsrc"
    if path.exists():
        return
    path.write_text(
        "enable_metrics=false\nuse_remote_inferencing=false\n",
        encoding="utf-8",
    )
    print(f"Created {path}")


def main() -> int:
    _ensure_spacy_model()
    # Import presidio/nemo only after the model exists so validation is meaningful.
    importlib.invalidate_caches()
    _patch_presidio()
    _patch_nemo()
    _ensure_nltk_data()
    _ensure_guardrailsrc()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
