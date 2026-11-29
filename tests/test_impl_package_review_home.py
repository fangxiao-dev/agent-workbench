from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_impl_package_journey import _cli, _init_v36, _review_record, _state, _template_cache  # noqa: E402

_ = _template_cache  # autouse session fixture that primes the repo template cache


def test_review_home_evidence_survives_a_review_home_change(tmp_path: Path, monkeypatch) -> None:
    repo, package, revision = _init_v36(tmp_path)
    monkeypatch.setenv("IMPL_PACKAGE_REVIEW_HOME", str(tmp_path / "home-a"))
    record = {**_review_record(revision, "TKT-01"), "artifact": "review-home:repo-hash/pkg-hash/initial/review-a.md"}
    added = _cli(repo, package, "evidence", "add", input_value=record)
    assert added.returncode == 0, added.stderr
    assert _state(package)["evidenceIndex"]["review:TKT-01"][0]["artifact"] == record["artifact"]

    # State carries the review-home-relative reference, not a machine path: another root still reads.
    monkeypatch.setenv("IMPL_PACKAGE_REVIEW_HOME", str(tmp_path / "home-b"))
    status = _cli(repo, package, "package", "status")
    assert status.returncode == 0, status.stderr
    assert record["artifact"] in json.dumps(_state(package))
    preflight = _cli(repo, package, "gate", "preflight")
    assert preflight.returncode in (0, 1), preflight.stderr
    assert "review-home" not in preflight.stderr


def test_package_local_review_evidence_still_requires_an_existing_file(tmp_path: Path) -> None:
    repo, package, revision = _init_v36(tmp_path)
    assert _cli(repo, package, "evidence", "add", input_value=_review_record(revision, "TKT-01")).returncode == 0
    missing = {**_review_record(revision, "TKT-01"), "artifact": "artifacts/missing-review.md"}
    rejected = _cli(repo, package, "evidence", "add", input_value=missing)
    assert rejected.returncode != 0
    assert "does not exist" in rejected.stderr
    malformed = {**_review_record(revision, "TKT-01"), "artifact": "review-home:../escape.md"}
    rejected = _cli(repo, package, "evidence", "add", input_value=malformed)
    assert rejected.returncode != 0
    assert "review-home" in rejected.stderr
