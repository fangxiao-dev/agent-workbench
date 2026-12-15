"""Gate root-cut fixes on the current Attempt's reviewed plan revision."""

from __future__ import annotations

import json
from pathlib import Path

from review_ledger import (
    LEDGER_NAME,
    ledger_package,
    ledger_tickets,
    package_review_directory,
    resolve_commit,
    resolve_repo_root,
    run_git,
)


def _git(repo: Path, *args: str) -> str:
    result = run_git(repo, *args)
    if result.returncode:
        raise ValueError(f"plan evidence unavailable: {result.stderr.strip() or 'git failed'}")
    return result.stdout.strip()


def _package_state(package: Path) -> dict:
    return json.loads((package / '.impl-package' / 'state.json').read_text(encoding='utf-8-sig'))


def _context(package: Path) -> tuple[Path, str]:
    root, _, _ = package_review_directory(package)
    repo = resolve_repo_root(root)
    state = _package_state(root)
    try:
        plan = state['attempt']['plan'].split('#', 1)[0]
    except (AttributeError, KeyError, TypeError) as error:
        raise ValueError('current Attempt has no valid plan path') from error
    path = (repo / plan).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError('current plan must be a file inside the package')
    return repo, path.relative_to(repo).as_posix()


def baseline(package: Path) -> dict:
    repo, plan = _context(package)
    _git(repo, 'rev-parse', f'HEAD:{plan}')
    return {'baseline': _git(repo, 'rev-parse', 'HEAD'), 'planPath': plan}


def check_plan_commit(package: Path, finding: dict, commit: str) -> str:
    repo, plan = _context(package)
    if plan != finding['rootCut']['planPath']:
        raise ValueError('root-cut plan path no longer matches the declaration')
    resolved = resolve_commit(repo, commit)
    before = _git(repo, 'rev-parse', f"{finding['rootCut']['baseline']}:{plan}")
    after = _git(repo, 'rev-parse', f'{resolved}:{plan}')
    if before == after or after == _git(repo, 'rev-parse', f'{resolved}^:{plan}'):
        raise ValueError('root-cut plan commit must change the current plan')
    if run_git(repo, 'merge-base', '--is-ancestor', finding['rootCut']['baseline'], resolved).returncode:
        raise ValueError('root-cut plan commit must descend from the declaration baseline')
    changes = _git(repo, 'diff', '--name-only', '-z', f'{resolved}^', resolved).split('\0')
    if changes != [plan, '']:
        raise ValueError('root-cut plan commit must change only the current plan; commit code separately')
    return resolved


def check_code_commit(package: Path, finding: dict, commit: str) -> str:
    repo = resolve_repo_root(package)
    resolved = resolve_commit(repo, commit)
    accepted_head = finding['rootCut']['acceptedHead']
    if resolved == accepted_head or run_git(repo, 'merge-base', '--is-ancestor', accepted_head, resolved).returncode:
        raise ValueError('root-cut code fix commit must follow the HEAD at plan PASS')
    return resolved


def plan_passed(package: Path, finding: dict, rounds: list[dict]) -> bool:
    cut = finding['rootCut']
    commit = cut.get('planCommit') or finding.get('fixCommit')
    if not commit:
        return False
    fixed_seq = cut.get('fixedSeq', finding.get('fixedSeq', 0))
    for row in rounds:
        if (row.get('phase') != 'plan' or row.get('closed') is not True
                or row.get('openSeq', 0) <= fixed_seq):
            continue
        if cut.get('planRound') is not None:
            if row['openSeq'] != cut['planRound']:
                continue
        elif row.get('group') != finding['group']:
            continue
        tracks = row.get('tracks')
        if not tracks or not all(track.get('verdict') == 'PASS' and track.get('reviewedHead') == commit
                                 for track in tracks.values()):
            continue
        repo, plan = _context(package)
        resolved = check_plan_commit(package, finding, commit)
        if run_git(repo, 'merge-base', '--is-ancestor', resolved, 'HEAD').returncode:
            return False
        blob = _git(repo, 'rev-parse', f'{resolved}:{plan}')
        index_blob = run_git(repo, 'rev-parse', '--verify', f':{plan}')
        return (_git(repo, 'rev-parse', f'HEAD:{plan}') == blob and index_blob.returncode == 0
                and index_blob.stdout.strip() == blob and _git(repo, 'hash-object', '--', plan) == blob)
    return False


def validate_dispatch(package: Path, event: dict) -> None:
    if event.get('mode') not in ('fix', 'implement'):
        return
    _, _, directory = package_review_directory(package)
    try:
        paths = sorted(directory.iterdir())
    except FileNotFoundError:
        return
    subject = event.get('subject', '')
    ticket = subject.removeprefix('ticket:') if isinstance(subject, str) and subject.startswith('ticket:') else None
    known_tickets = None
    for path in paths:
        if not path.name.endswith('.rounds.json'):
            continue
        ledger = path.with_name(path.name[:-len('.rounds.json')] + '.md')
        try:
            if (path.is_symlink() or ledger.is_symlink() or not LEDGER_NAME.fullmatch(ledger.name)
                    or not ledger.is_file() or ledger_package(ledger) is None):
                raise ValueError('missing or invalid companion ledger')
            state = json.loads(path.read_text(encoding='utf-8'))
            rounds, findings = state['rounds'], state['findings']
            if not isinstance(rounds, list) or not isinstance(findings, list):
                raise ValueError('rounds and findings must be arrays')
            for row in rounds:
                if (not isinstance(row, dict) or not isinstance(row.get('tracks'), dict)
                        or not row['tracks'] or any(not isinstance(track, dict) for track in row['tracks'].values())
                        or not isinstance(row.get('group'), str) or not isinstance(row.get('phase'), str)
                        or type(row.get('closed')) is not bool):
                    raise ValueError('invalid review round')
            tickets = ledger_tickets(ledger)
            for finding in findings:
                if (not isinstance(finding, dict) or not isinstance(finding.get('id'), str)
                        or finding.get('source') not in ('impl-drift', 'plan-gap')
                        or finding.get('status') not in ('open', 'fixed', 'verified', 'downgraded')):
                    raise ValueError('invalid finding')
                root_cut = finding.get('rootCut')
                if root_cut is None:
                    continue
                if isinstance(root_cut, dict) and root_cut.get('decision') == 'keep':
                    if not isinstance(root_cut.get('reason'), str) or not root_cut['reason'].strip():
                        raise ValueError('root-cut keep has no contract basis')
                    continue
                if not isinstance(root_cut, (dict, str)) or (isinstance(root_cut, dict)
                        and root_cut.get('decision') != 'shrink'):
                    raise ValueError('invalid root-cut decision')
                scope = finding.get('tickets') or tickets
                if not isinstance(scope, list) or any(not isinstance(item, str) or not item.strip() for item in scope):
                    raise ValueError('invalid finding ticket scope')
                if known_tickets is None:
                    known_tickets = _package_state(package).get('tickets', {})
                    if not isinstance(known_tickets, dict):
                        raise ValueError('invalid current Attempt tickets')
                if ticket and scope and set(scope) <= known_tickets.keys() and ticket not in scope:
                    continue
                options = f'--ledger "{ledger.as_posix()}" --group "{finding["group"]}" --id "{finding["id"]}"'
                if isinstance(root_cut, str):
                    raise ValueError(f"finding {finding['id']} needs an explicit root-cut shrink or keep decision; "
                                     f"use triage reopen {options}")
                if (finding['source'] == 'plan-gap' or 'planRound' not in root_cut
                        or not plan_passed(package, finding, rounds)):
                    next_step = (f"pin the revised plan with triage fixed {options} --commit <Plan commit>, then pass a plan round"
                                 if finding['source'] == 'plan-gap' else
                                 f"run triage reopen {options} --root-cut shrink if the Plan drifted")
                    raise ValueError(f"root-cut finding {finding['id']} requires a matching plan revision and PASS "
                                     f"before dispatch; {next_step}")
        except (KeyError, TypeError, OSError, ValueError) as error:
            raise ValueError(f'invalid or blocking review ledger {path.name}: {error}') from error
