"""Read-only inventory of active entry points. Length never determines exit status."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]


def body_lines(text):
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        lines = lines[lines.index("---", 1) + 1:]
    return sum(bool(line.strip()) for line in lines)


def inventory():
    registry = (ROOT / "registry/third-party-skills.md").read_text(encoding="utf8")
    external = {name for row in registry.splitlines() if row.startswith("| ")
                for name in row.split("|")[1].strip().split("、")}
    external = {f"skills/{name}/SKILL.md" for name in external}
    mixed = {f"skills/{name}/SKILL.md" for name in (
        "brainstorming", "executing-plans", "validation-harness", "ui-ux-pro-max")}
    mixed.update(f"plugin-marketplace/plugins/impl-package/skills/{name}/SKILL.md"
                 for name in ("review-architecture", "review-code", "review-code-by-spec"))
    for folder in ("skills", "plugin-marketplace/plugins"):
        for path in sorted((ROOT / folder).rglob("SKILL.md")):
            rel = path.relative_to(ROOT)
            if set(rel.parts) & {"archive", "archives", "deprecated", "skills-deprecated", "sub-skills", "node_modules", ".venv", "fixtures", "tests"}:
                continue
            if folder != "skills" and rel.parts[3:4] != ("skills",):
                continue
            key = rel.as_posix()
            origin = "混合或引入" if key in mixed else "登记外源" if key in external else "本地候选"
            yield origin, path.parent.name, body_lines(path.read_text(encoding="utf-8-sig")), key


if __name__ == "__main__":
    assert body_lines("---\nname: test\n---\n# Test\n  \n---") == 2
    sys.stdout.reconfigure(encoding="utf8")
    for origin, name, lines, path in inventory():
        print(origin, name, lines, "提示" if lines > 60 and origin == "本地候选" else "-", path, sep="\t")
