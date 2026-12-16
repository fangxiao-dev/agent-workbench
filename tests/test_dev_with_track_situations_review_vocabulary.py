from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SITUATIONS = (
    ROOT
    / "plugin-marketplace"
    / "plugins"
    / "impl-package"
    / "skills"
    / "dev-with-track"
    / "situations.yaml"
)


def test_situations_do_not_reference_retired_sdd_review_or_worker_vocabulary() -> None:
    text = SITUATIONS.read_text(encoding="utf-8")

    for retired in (
        "mode=review",
        "checkpoint|closure",
        "scope=closure",
        "scope=<",
        "worker=<",
    ):
        assert retired not in text
