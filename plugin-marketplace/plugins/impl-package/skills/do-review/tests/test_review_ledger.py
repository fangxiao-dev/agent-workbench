from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock


DO_REVIEW_DIR = Path(__file__).resolve().parents[1]
SCRIPT_PATH = DO_REVIEW_DIR / "scripts" / "review_ledger.py"


def load_module():
    spec = importlib.util.spec_from_file_location("review_ledger", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ReviewLedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.module = load_module()
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name).resolve()
        self.repo = root / "repo"
        self.repo.mkdir()
        self.package = self.repo / "package"
        (self.package / ".impl-package").mkdir(parents=True)
        (self.package / ".impl-package" / "state.json").write_text(
            json.dumps({"attempt": {"id": "attempt-2"}}), encoding="utf-8"
        )
        self.git("init", "-q")
        self.git("config", "user.email", "review@example.test")
        self.git("config", "user.name", "Review Test")
        (self.repo / "contract.md").write_text("contract v1\n", encoding="utf-8")
        (self.repo / "code.txt").write_text("before\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD").stdout.strip()
        (self.repo / "code.txt").write_text("after\n", encoding="utf-8")
        self.git("commit", "-qam", "head")
        self.head = self.git("rev-parse", "HEAD").stdout.strip()

        temp_root = root / "temp"
        temp_root.mkdir()
        self.temp_root = temp_root
        self.review_home = root / "review-home"
        env = mock.patch.dict(
            os.environ,
            {"TEMP": str(temp_root), "TMP": str(temp_root), "IMPL_PACKAGE_REVIEW_HOME": str(self.review_home)},
        )
        env.start()
        self.addCleanup(env.stop)

    def git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-C", str(self.repo), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )

    def create_args(self, *extra: str, base: str | None = None, head: str | None = None) -> list[str]:
        return [
            "create",
            "--repo-root",
            str(self.repo),
            "--package",
            str(self.package),
            "--ticket",
            "T01",
            "--base",
            base or self.base,
            "--head",
            head or self.head,
            *extra,
            "--mode",
            "single",
            "--round-cap",
            "2",
            "--timestamp",
            "2601010900",
        ]

    def run_cli(self, argv: list[str], stdin: str = "") -> tuple[int, str, str]:
        out = io.StringIO()
        err = io.StringIO()
        with (
            mock.patch.object(self.module.sys, "stdin", io.StringIO(stdin)),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            code = self.module.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_write_keeps_topic_and_terminal_headers_unchanged(self) -> None:
        code, out, err = self.run_cli(self.create_args())
        self.assertEqual(code, 0, err)
        path = Path(json.loads(out)["ledgerPath"])
        original = path.read_text(encoding="utf-8")
        for header in ("", "- Topic: `shared`\n", "- Terminal: `true`\n"):
            baseline = original.replace("- Review slug:", header + "- Review slug:")
            path.write_text(baseline, encoding="utf-8")
            for field in ("- Topic: `shared`\n", "- Terminal: `true`\n"):
                variants = ([baseline.replace(field, ""), baseline.replace(field, field.replace("shared", "other").replace("true", "false"))]
                            if field in baseline else [baseline.replace("- Review slug:", field + "- Review slug:")])
                for changed in variants:
                    with self.subTest(header=header, changed=changed[-40:]):
                        result, _, _ = self.run_cli(["write", "--ledger", str(path)], changed)
                        self.assertEqual(result, 2)
                        self.assertEqual(path.read_text(encoding="utf-8"), baseline)
            body = baseline + "\n## Note\n```markdown\n- Topic: `example`\n- Terminal: `true`\n```\n"
            result, _, err = self.run_cli(["write", "--ledger", str(path)], body)
            self.assertEqual(result, 0, err)
            self.assertEqual(self.module.ledger_header_value(path, "Topic"), "shared" if "Topic" in header else None)
            self.assertEqual(self.module.is_terminal_ledger(path), "Terminal" in header)

    def test_create_atomically_records_resolved_run_and_head_blob(self) -> None:
        (self.repo / "contract.md").write_text("uncommitted mutation\n", encoding="utf-8")
        code, out, err = self.run_cli(self.create_args("--source", "contract.md"))
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        path = Path(payload["ledgerPath"])
        self.assertEqual(path.name, f"2601010900-t01-{self.head[:7]}.md")
        self.assertTrue(path.exists())
        self.assertEqual(payload["resolved_base_sha"], self.base)
        self.assertEqual(payload["resolved_head_sha"], self.head)
        self.assertEqual(payload["diff_range"], f"{self.base}...{self.head}")
        self.assertEqual(payload["state"], "no-group")
        self.assertIn(" open --ledger ", payload["next"])
        self.assertEqual(
            payload["contract_sources"],
            [
                {
                    "path": "contract.md",
                    "git_object_id": self.git("rev-parse", f"{self.head}:contract.md").stdout.strip(),
                    "sha256": hashlib.sha256(b"contract v1\n").hexdigest(),
                }
            ],
        )
        content = path.read_text(encoding="utf-8")
        self.assertIn(f"Resolved base SHA: `{self.base}`", content)
        self.assertIn(f"Resolved head SHA: `{self.head}`", content)
        self.assertIn(f"Diff range: `{self.base}...{self.head}`", content)
        self.assertIn('"git_object_id":', content)
        self.assertIn("Review phase: `pending`", content)
        self.assertIn("Safety applicability / evidence / coverage: `pending`", content)

    def test_create_accepts_absolute_source_inside_repo(self) -> None:
        code, out, err = self.run_cli(self.create_args("--source", str(self.repo / "contract.md")))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["contract_sources"][0]["path"], "contract.md")

    def test_create_is_fail_closed_on_duplicate(self) -> None:
        code, out, err = self.run_cli(self.create_args())
        self.assertEqual(code, 0, err)
        path = Path(json.loads(out)["ledgerPath"])
        before = path.read_text(encoding="utf-8")
        code, out, err = self.run_cli(self.create_args())
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("refusing to overwrite", err)
        self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_create_requires_package_and_tickets(self) -> None:
        args = [part for part in self.create_args() if part not in ("--package", str(self.package))]
        code, _out, err = self.run_cli(args)
        self.assertEqual(code, 2)
        self.assertIn("--package is required", err)
        code, _out, err = self.run_cli([part for part in self.create_args() if part not in ("--ticket", "T01")])
        self.assertEqual(code, 2)
        self.assertIn("--ticket is required", err)

    def test_ledger_lives_in_the_derived_external_directory_and_rejects_temp(self) -> None:
        code, out, err = self.run_cli(self.create_args("--ticket", "T02"))
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        path = Path(payload["ledgerPath"])
        directory = self.module.package_review_directory(self.package)[2]
        self.assertEqual(path.parent, directory)
        self.assertTrue(payload["ledgerRef"].startswith("review-home:"))
        self.assertNotIn("ledger_path", payload)
        content = path.read_text(encoding="utf-8")
        self.assertEqual(content.splitlines()[2], f"- Ledger path: `{payload['ledgerRef']}`")
        self.assertIn(f"- Package: `{self.package}`", content)
        self.assertIn("- Tickets: `T01, T02`", content)

        code, shown, err = self.run_cli(["show", "--ledger", str(path)])
        self.assertEqual(code, 0, err)
        self.assertEqual(shown, content)
        code, _written, err = self.run_cli(
            ["write", "--ledger", payload["ledgerRef"]], stdin="# updated package ledger\n"
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(path.read_text(encoding="utf-8"), "# updated package ledger\n")

        temp_path = self.temp_root / "do-review" / path.name
        code, _out, err = self.run_cli(["show", "--ledger", str(temp_path)])
        self.assertEqual(code, 2)
        self.assertIn("review directory", err)

    def test_review_home_defaults_override_and_relative_override(self) -> None:
        home = Path(self._tmp.name).resolve() / "home"
        home.mkdir()
        local = Path(self._tmp.name).resolve() / "local"
        xdg = Path(self._tmp.name).resolve() / "xdg"
        cases = [
            ("win32", {"LOCALAPPDATA": str(local)}, local / "impl-package" / "reviews"),
            ("win32", {}, home / "AppData" / "Local" / "impl-package" / "reviews"),
            ("darwin", {}, home / "Library" / "Application Support" / "impl-package" / "reviews"),
            ("linux", {"XDG_STATE_HOME": str(xdg)}, xdg / "impl-package" / "reviews"),
            ("linux", {}, home / ".local" / "state" / "impl-package" / "reviews"),
        ]
        for platform, env, expected in cases:
            with (
                mock.patch.object(self.module.sys, "platform", platform),
                mock.patch.object(Path, "home", new=lambda: home),
                mock.patch.dict(os.environ, env, clear=True),
            ):
                self.assertEqual(self.module.review_home(), expected.resolve())
        with (
            mock.patch.object(self.module.sys, "platform", "win32"),
            mock.patch.object(Path, "home", new=lambda: home),
            mock.patch.dict(os.environ, {"LOCALAPPDATA": str(local), "IMPL_PACKAGE_REVIEW_HOME": "relative/reviews"}, clear=True),
        ):
            self.assertEqual(self.module.review_home(), (local / "impl-package" / "reviews").resolve())
        with (
            mock.patch.object(self.module.sys, "platform", "win32"),
            mock.patch.dict(os.environ, {"IMPL_PACKAGE_REVIEW_HOME": str(self.review_home)}, clear=True),
        ):
            self.assertEqual(self.module.review_home(), self.review_home.resolve())

    def test_review_home_ref_rejects_drive_unc_root_and_parent_paths(self) -> None:
        for bad in (
            r"review-home:C:/x.md",
            r"review-home:C:\x.md",
            "review-home://server/share/x.md",
            r"review-home:\\server\share\x.md",
            "review-home:/x.md",
            "review-home:../x.md",
            "review-home:a/C:/x.md",
        ):
            with self.assertRaises(self.module.ReviewRunError):
                self.module.resolve_review_home_ref(bad)
        self.assertEqual(
            self.module.resolve_review_home_ref("review-home:a/b.md"),
            self.review_home.resolve() / "a" / "b.md",
        )

    def test_worktrees_share_one_package_directory_and_hashes_avoid_name_collisions(self) -> None:
        package = self.repo / "docs" / "pkg"
        (package / ".impl-package").mkdir(parents=True)
        (package / ".impl-package" / "state.json").write_text(json.dumps({"attempt": {"id": "initial"}}), encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "package")
        worktree = Path(self._tmp.name).resolve() / "worktree"
        subprocess.run(["git", "-C", str(self.repo), "worktree", "add", "-q", "--detach", str(worktree)], check=True)
        self.addCleanup(subprocess.run, ["git", "-C", str(self.repo), "worktree", "remove", "--force", str(worktree)], check=False)
        first = self.module.package_review_directory(package)[2]
        second = self.module.package_review_directory(worktree / "docs" / "pkg")[2]
        self.assertEqual(first, second)

        collision_a = self.repo / "a" / "b-c" / "pkg"
        collision_b = self.repo / "a-b" / "c" / "pkg"
        for directory in (collision_a, collision_b):
            (directory / ".impl-package").mkdir(parents=True)
            (directory / ".impl-package" / "state.json").write_text(json.dumps({"attempt": {"id": "initial"}}), encoding="utf-8")
        self.assertNotEqual(
            self.module.package_review_directory(collision_a)[2],
            self.module.package_review_directory(collision_b)[2],
        )

    def test_create_rejects_empty_three_dot_diff_without_ledger(self) -> None:
        code, out, err = self.run_cli(self.create_args(base=self.base, head=self.base))
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("empty diff", err)

    def test_create_rejects_bad_ref_without_ledger(self) -> None:
        code, out, err = self.run_cli(self.create_args(base="missing-review-base"))
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("Needed a single revision", err)

    def test_create_rejects_source_missing_from_resolved_head_without_ledger(self) -> None:
        (self.repo / "untracked.md").write_text("working tree only\n", encoding="utf-8")
        code, out, err = self.run_cli(self.create_args("--source", "untracked.md"))
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("not a Git blob in resolved head", err)

    def test_create_rejects_non_utf8_head_blob_without_ledger(self) -> None:
        (self.repo / "binary.dat").write_bytes(b"\xff\xfe")
        self.git("add", "binary.dat")
        self.git("commit", "-qm", "binary source")
        head = self.git("rev-parse", "HEAD").stdout.strip()
        code, out, err = self.run_cli(self.create_args("--source", "binary.dat", head=head))
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("not valid UTF-8", err)

    def test_create_rejects_source_outside_repository_without_ledger(self) -> None:
        outside = self.repo.parent / "outside.md"
        outside.write_text("outside\n", encoding="utf-8")
        code, out, err = self.run_cli(self.create_args("--source", str(outside)))
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("escapes repository", err)

    def test_write_atomically_replaces_and_refuses_empty(self) -> None:
        code, out, err = self.run_cli(self.create_args())
        self.assertEqual(code, 0, err)
        path = Path(json.loads(out)["ledgerPath"])
        code, _out, _err = self.run_cli(["write", "--ledger", str(path)], stdin="# updated ledger\n")
        self.assertEqual(code, 0)
        self.assertEqual(path.read_text(encoding="utf-8"), "# updated ledger\n")
        self.assertFalse(path.with_suffix(path.suffix + ".tmp").exists())
        code, _out, _err = self.run_cli(["write", "--ledger", str(path)], stdin="   \n")
        self.assertEqual(code, 2)
        self.assertEqual(path.read_text(encoding="utf-8"), "# updated ledger\n")

    def test_write_rejects_path_outside_sandbox(self) -> None:
        outside = self.repo.parent / f"2601010900-t01-{self.head[:7]}.md"
        code, _out, _err = self.run_cli(["write", "--ledger", str(outside)], stdin="# nope\n")
        self.assertEqual(code, 2)
        self.assertFalse(outside.exists())

    def test_show_reads_back_content(self) -> None:
        code, out, err = self.run_cli(self.create_args())
        self.assertEqual(code, 0, err)
        path = Path(json.loads(out)["ledgerPath"])
        code, out, err = self.run_cli(["show", "--ledger", str(path)])
        self.assertEqual(code, 0, err)
        self.assertEqual(out, path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
