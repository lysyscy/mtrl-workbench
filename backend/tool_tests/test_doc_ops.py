"""Drive the document and closeout commands against disposable Git checkouts."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys

import pytest


REPO = Path(__file__).resolve().parents[2]
CLI = REPO / 'tools/audit/doc_ops.py'
RUNTIME = 'tools/_vendor/setup_solo_workflow/artifact_lifecycle.py'
COMMIT = 'a' * 40


def command(root, *args, expected=0, stdin=None):
    result = subprocess.run(args, cwd=root, encoding='utf-8', capture_output=True, check=False, input=stdin)
    assert result.returncode == expected, (args, result.stdout, result.stderr)
    return result.stdout


def git(root, *args, expected=0, stdin=None):
    return command(root, 'git', *args, expected=expected, stdin=stdin).strip()


def doc(root, config_path, action, *args, expected=0):
    output = command(root, sys.executable, '-B', '-X', 'utf8', str(CLI), action,
                     '--config', str(config_path), '--root', str(root), *args, expected=expected)
    return json.loads(output)


def put(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding='utf-8', newline='\n')
    return path


def put_json(path, value):
    return put(path, json.dumps(value, ensure_ascii=False))


def task(root, name, **changes):
    fields = dict(id=name, kind='story', status='pending', parent=None, children=[], blocked_by=[],
                  worktree=None, worktree_state=None, managed_runs=[], remaining_acceptance=['confirm result'],
                  next_step='inspect output', updated_at='2026-11-27T12:00:00+00:00')
    fields.update(changes)
    metadata = '\n'.join(f'{key}: {json.dumps(value, ensure_ascii=False)}' for key, value in fields.items())
    return put(root / f'work/{name}.md', f'---\n{metadata}\n---\n\n# Task {name}\n')


def receipt(root, run_id, action, commit, at, pid):
    put_json(root / f'proof/{run_id}/data/release.json', {
        'event': action, 'ok': True, 'revision': commit, 'listener': {'process': pid}, 'time': at,
    })


@pytest.fixture
def checkout(tmp_path):
    root = tmp_path / 'src'
    root.mkdir()
    git(root, 'init', '--initial-branch=trunk')
    config = {
        'schema_version': 1,
        'git': {'base': 'trunk', 'remote': 'archive', 'worktree_root': '../trees'},
        'entry': {
            'status_path': 'handbook/index.md', 'release_heading': '## Running now',
            'view_start': '<!-- Begin activity -->', 'view_end': '<!-- End activity -->',
            'active_heading': '## Activity', 'worktree_heading': '## Checkouts',
            'labels': {'status': 'State', 'acceptance': 'Accept', 'next': 'Next', 'none': 'None'},
            'release_limit': 2, 'utc_offset_minutes': -300,
            'release_history_note': 'Find earlier runs in Git history and local receipts.',
            'release_sources': [{'glob': 'proof/*/data/release.json', 'run_id_parent': 1}],
            'release_verified': {'ok': True},
            'release_fields': {'action': 'event', 'product_commit': 'revision',
                               'pid': 'listener.process', 'finished_at': 'time'},
            'release_actions': ['rollout', 'reload'],
        },
        'tasks': {'glob': 'work/*.md', 'id_pattern': '[a-z]+-[a-z]+', 'kinds': ['story'],
                  'statuses': ['pending', 'finished'], 'finished_states': ['finished']},
        'closeout': {'worktrees': []},
    }
    config_path = put_json(tmp_path / 'settings.json', config)
    put(root / '.gitignore', '/proof/\n/runtime/\n/outputs/\n/.artifacts/\n')
    status = put(root / 'handbook/index.md', '# Dashboard\n\n## Running now\n\n'
                 '<!-- Begin activity -->\n\n<!-- End activity -->\n')
    receipt(root, 'old', 'rollout', COMMIT, '2026-11-26T12:00:00+00:00', 421)
    receipt(root, 'new', 'reload', COMMIT, '2026-11-26T12:30:00+00:00', 475)
    git(root, 'add', '--', '.gitignore', 'handbook/index.md')
    return root, config_path, config, status


def test_generic_engine_has_no_project_identifiers():
    files = [CLI, *(CLI.parent / 'doc_ops').glob('*.py')]
    for path in files:
        text = path.read_text(encoding='utf-8').casefold()
        for token in ('mtrl', 'tail-', 'frontend-release', 'notice-fetch', 'docs/status.md', '设备', '前端打磨'):
            assert token not in text, (path.name, token)


def test_links_distinguish_untracked_from_missing_and_ignore_code_and_external_links(checkout):
    root, config_path, _, status = checkout
    put(root / 'handbook/notes/已登记.md', '# Tracked\n')
    put(root / 'handbook/notes/file (one).md', '# Spaces\n')
    put(root / 'handbook/draft.md', '# Local only\n')
    git(root, 'add', '--', 'handbook/notes')
    put(status, r"""# Dashboard

[Windows path](notes\已登记.md)
[Encoded filename](notes/file%20%28one%29.md#spaces)
[Hosted](https://example.com/some/file)
[Same document](#dashboard)
Examples like `[inline](inline-example.md)` and <!-- [comment](comment.md) --> stay literal.

```text
[Sample](fenced-example.md)
```

[draft](draft.md)
[missing](missing.md)
See [reference][note].

[note]: <notes/file (one).md>
""")
    result = doc(root, config_path, 'links', expected=1)
    assert result['local_links_examined'] == 5
    assert [(item['code'], item['target']) for item in result['diagnostics']] == [
        ('LINK_UNTRACKED_TARGET', 'handbook/draft.md'),
        ('LINK_MISSING_TARGET', 'handbook/missing.md'),
    ]


def test_task_schema_parent_backlinks_and_retired_worktree_consistency(checkout):
    root, config_path, config, _ = checkout
    task(root, 'top-task', children=['wrong-child'])
    task(root, 'child-task', parent='top-task', worktree='retired-tree', worktree_state='in-use')
    task(root, 'invalid-task', remaining_acceptance='requires an array')
    git(root, 'add', '--', 'work')
    config['closeout']['worktrees'].append(
        {'id': 'retired-tree', 'state': 'retired', 'label': 'Old checkout', 'reason': 'Already ended'},
    )
    put_json(config_path, config)
    result = doc(root, config_path, 'check', expected=1)
    assert {item['code'] for item in result['diagnostics']} == {
        'TASK_SCHEMA_INVALID', 'TASK_PARENT_BACKLINK', 'TASK_CHILD_BACKLINK', 'TASK_RETIRED_WORKTREE',
    }

    task(root, 'top-task', children=['child-task'])
    task(root, 'child-task', parent='top-task', worktree_state='retired')
    task(root, 'invalid-task')
    assert doc(root, config_path, 'refresh')['task_count'] == 3
    assert doc(root, config_path, 'check')['diagnostics'] == []


def test_refresh_rebuilds_release_and_active_view_and_check_detects_drift(checkout):
    root, config_path, _, status = checkout
    task(root, 'open-task')
    task(root, 'done-task', status='finished')
    git(root, 'add', '--', 'work')
    assert doc(root, config_path, 'refresh')['changed']
    text = status.read_text(encoding='utf-8')
    assert '| 2026-11-26T07:30:00-05:00 | `new` | `reload`' in text
    assert text.index('`new`') < text.index('`old`')
    assert '[Task open-task](../work/open-task.md)' in text
    assert 'done-task' not in text
    assert not doc(root, config_path, 'refresh')['changed']
    assert not doc(root, config_path, 'check')['changed']

    task(root, 'open-task', next_step='new next step')
    put(status, text.replace('| 475 |', '| 999 |'))
    drift = doc(root, config_path, 'check', expected=1)
    assert {item['code'] for item in drift['diagnostics']} == {'ACTIVE_VIEW_DRIFT', 'RELEASE_SECTION_DRIFT'}
    assert '| 999 |' in status.read_text(encoding='utf-8')
    assert doc(root, config_path, 'refresh')['changed']
    assert not doc(root, config_path, 'check')['diagnostics']


def commit(root, *parents):
    tree = git(root, 'write-tree')
    return git(root, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
               'commit-tree', tree, *parents, '-m', 'Disposable closeout fixture')


@pytest.fixture
def closeout_repo(checkout, tmp_path):
    root, config_path, config, _ = checkout
    base = commit(root)
    git(root, 'update-ref', 'refs/heads/trunk', base)
    bare = tmp_path / 'archive.git'
    git(root, 'clone', '--bare', '--no-hardlinks', str(root), str(bare))
    git(root, 'remote', 'add', 'archive', str(bare))
    return root, config_path, config, base, bare


@pytest.fixture
def runtime_cli(closeout_repo):
    root, config_path, config, _, _ = closeout_repo
    script = root / RUNTIME
    script.parent.mkdir(parents=True)
    script.write_bytes((REPO / RUNTIME).read_bytes())
    config['closeout']['runs'] = {'runtime': RUNTIME, 'root': '.artifacts/runs'}
    put_json(config_path, config)
    return [sys.executable, '-B', '-X', 'utf8', str(script)]


def register_run(project, runtime_cli, area, name, kind):
    command(project, *runtime_cli, 'register', '--root', str(area), '--group', name, '--kind', kind,
            '--owner', 'fixture', '--reason', 'Exercise the real lifecycle runtime')
    return area / name / 'run.json'


def test_closeout_rechecks_plan_and_finalizers_and_converges(closeout_repo, runtime_cli, tmp_path):
    root, config_path, config, base, bare = closeout_repo
    receipt(root, 'saved-job', 'rollout', base, '2026-11-25T12:00:00+00:00', 550)
    handoff = put(root / 'outputs/old.md', '# Superseded handoff\n')
    unknown = put(root / 'outputs/releases/unknown/value.txt', 'unknown')
    current = put(root / f'outputs/releases/{COMMIT[:12]}/bundle.txt', 'current')
    rollback = put(root / 'outputs/releases/rollback/bundle.txt', 'rollback')
    put_json(root / 'outputs/retention.json', {'version': 1, 'previous': str(rollback.parent),
                                             'enrolled': {current.parent.name: 'sample', 'rollback': 'sample'}})

    run_root = root / 'runtime'
    command(root, *runtime_cli, 'enroll', '--root', str(run_root), '--project', str(root))
    for name, kind in [('temporary-run', 'work'), ('rejected-run', 'evidence'), ('protected-run', 'evidence')]:
        register_run(root, runtime_cli, run_root, name, kind)
        put(run_root / name / 'notes.txt', name)
    protected = put(root / 'outputs/keep.txt', 'other local material')

    specs, paths = [], {}
    for name, state in [('finished-tree', 'settled'), ('blocked-tree', 'running')]:
        path = tmp_path / 'trees' / name
        git(root, 'worktree', 'add', '-b', name, str(path), 'trunk')
        git(bare, 'update-ref', f'refs/heads/{name}', base)
        git(root, 'update-ref', f'refs/remotes/archive/{name}', base)
        paths[name] = path
        specs.append({
            'id': name, 'branch': name, 'head': base, 'state': 'retiring', 'label': name,
            'reason': 'Disposable closeout fixture', 'consumers_checked': True,
            'thread_bindings': [{'id': name + '-owner', 'state': state}],
        })
    specs[1]['runs'] = [{'id': 'protected-run', 'location': 'primary'}]
    config['closeout'].update(
        worktrees=specs,
        handoffs=[{'path': 'outputs/old.md', 'sha256': hashlib.sha256(handoff.read_bytes()).hexdigest(),
                   'saved_commit': base, 'run_id': 'saved-job', 'action': 'rollout', 'reason': 'Saved and released'}],
        runs={'runtime': RUNTIME, 'root': 'runtime', 'retention_days': 30,
              'release': [{'id': name, 'kind': kind, 'owner': 'fixture', 'released_on': '2026-01-01',
                           'reason': 'Approved release'} for name, kind in
                          [('temporary-run', 'work'), ('rejected-run', 'evidence')]]},
        retention={'path': 'outputs/retention.json', 'directories': 'outputs/releases',
                   'registry_field': 'enrolled', 'rollback_field': 'previous', 'schema_version': 1,
                   'dir_pattern': '[a-z]+', 'revision_prefix_length': 12},
    )
    put_json(config_path, config)
    plan_path = tmp_path / 'plan.json'
    plan = doc(root, config_path, 'closeout-plan', '--out', str(plan_path))
    assert plan == json.loads(plan_path.read_text(encoding='utf-8'))
    assert [(item['kind'], item['id']) for item in plan['actions']] == [
        ('retire_worktree', 'finished-tree'), ('remove_stale_handoff', 'outputs/old.md'),
        ('close_run', 'rejected-run'), ('close_run', 'temporary-run'),
    ]
    assert plan['actions'][2]['arguments'] == ['close', '--group', 'rejected-run', '--days', '30']
    assert plan['actions'][3]['arguments'] == ['close', '--group', 'temporary-run', '--discard-work']
    assert plan['blocked'][0]['id'] == 'blocked-tree'
    assert {item['code'] for item in plan['blocked'][0]['finalizers']} == {'THREAD_UNSETTLED', 'MANAGED_RUN_RETAINED'}
    assert plan['worktrees'][1]['diff_vs_remote_base'] == {'ahead': 0, 'behind': 0}
    assert [(item['id'], item['reason']) for item in plan['review']] == [('unknown', 'unknown-ownership')]
    assert handoff.exists() and paths['finished-tree'].exists()

    config['closeout']['preview_registries'] = ['runtime/previews/*.json']
    put_json(config_path, config)
    registration = put_json(root / 'runtime/previews/slot.json', {
        'source_root': str(paths['finished-tree']),
        'owner_path': str(root / 'runtime/preview-receipt.json'),
    })
    with_preview = doc(root, config_path, 'closeout-plan')
    assert 'finished-tree' not in {item['id'] for item in with_preview['actions']}
    assert next(item for item in with_preview['blocked'] if item['id'] == 'finished-tree')['finalizers'] == [
        {'code': 'WORKTREE_PREVIEW_REGISTERED', 'record': str(registration)},
    ]
    receipt_path = put_json(root / 'runtime/preview-receipt.json', {'source_root': str(paths['finished-tree'])})
    put_json(registration, {'owner_path': str(receipt_path)})
    assert doc(root, config_path, 'closeout-plan') == with_preview

    receipt_path.unlink()
    unresolved = doc(root, config_path, 'closeout-plan')
    assert 'finished-tree' not in {item['id'] for item in unresolved['actions']}
    assert next(item for item in unresolved['blocked'] if item['id'] == 'finished-tree')['finalizers'] == [
        {'code': 'WORKTREE_PREVIEW_SOURCE_UNCONFIRMED', 'record': str(registration)},
    ]
    registration.unlink()
    del config['closeout']['preview_registries']
    put_json(config_path, config)

    note = run_root / 'temporary-run/notes.txt'
    put(note, 'changed after approval')
    refused = doc(root, config_path, 'closeout-apply', '--plan', str(plan_path), expected=1)
    assert refused['diagnostics'] == [{'code': 'PLAN_STALE'}]
    assert refused['applied'] == [] and handoff.exists() and paths['finished-tree'].exists() and note.exists()

    approved = tmp_path / 'rechecked.json'
    doc(root, config_path, 'closeout-plan', '--out', str(approved))
    result = doc(root, config_path, 'closeout-apply', '--plan', str(approved))
    assert len(result['applied']) == 4
    assert not handoff.exists() and not paths['finished-tree'].exists()
    assert 'finished-tree' not in git(root, 'worktree', 'list', '--porcelain')
    assert git(root, 'for-each-ref', '--format=%(refname)', 'refs/heads/finished-tree',
               'refs/remotes/archive/finished-tree') == ''
    assert git(bare, 'for-each-ref', '--format=%(refname)', 'refs/heads/finished-tree') == ''
    assert paths['blocked-tree'].exists() and git(bare, 'rev-parse', 'refs/heads/blocked-tree') == base
    assert current.exists() and rollback.exists() and unknown.exists() and protected.exists()
    work = json.loads((run_root / 'temporary-run/run.json').read_text(encoding='utf-8'))
    evidence = json.loads((run_root / 'rejected-run/run.json').read_text(encoding='utf-8'))
    assert work['state'] == 'deleted' and not note.exists()
    assert evidence['state'] == 'closed' and evidence['days'] == 30
    assert (run_root / 'rejected-run/notes.txt').read_text(encoding='utf-8') == 'rejected-run'

    second = doc(root, config_path, 'closeout-plan')
    assert second['actions'] == []
    assert [item['id'] for item in second['blocked']] == ['blocked-tree']


def add_worktree(root, name):
    path = root.parent / 'trees' / name
    git(root, 'worktree', 'add', '-b', name, str(path), 'trunk')
    spec = {'id': name, 'branch': name, 'head': git(path, 'rev-parse', 'HEAD'),
            'state': 'retiring', 'label': name, 'reason': 'Finished fixture',
            'consumers_checked': True, 'thread_bindings': []}
    return path, spec


def apply_with_plan(root, config_path, plan_path):
    doc(root, config_path, 'closeout-plan', '--out', str(plan_path))
    return doc(root, config_path, 'closeout-apply', '--plan', str(plan_path))


def apply_in_process(root, config_path, plan_path, patch):
    patch.syspath_prepend(str(CLI.parent))
    main = runpy.run_path(str(CLI))['main']
    return main(['closeout-apply', '--root', str(root), '--config', str(config_path), '--plan', str(plan_path)])


def test_unowned_disk_orphan_requires_review_and_keeps_contents(closeout_repo, tmp_path):
    root, config_path, _, _, _ = closeout_repo
    orphan = tmp_path / 'trees' / 'disk-only'
    note = put(orphan / 'note.txt', 'local material')
    plan = doc(root, config_path, 'closeout-plan', '--strict', expected=1)
    assert plan['disk_orphans'] == [{
        'id': orphan.name, 'path': str(orphan), 'kind': 'directory', 'protected_runs': [],
        'disposition': 'review', 'reason': 'unknown-worktree-ownership',
    }]
    assert plan['actions'] == []
    assert apply_with_plan(root, config_path, tmp_path / 'orphan.json')['applied'] == []
    assert note.read_text(encoding='utf-8') == 'local material'


def test_missing_configured_remote_blocks_retirement(closeout_repo):
    root, config_path, config, _, _ = closeout_repo
    path, spec = add_worktree(root, 'finished-tree')
    config['closeout']['worktrees'] = [spec]
    put_json(config_path, config)
    assert doc(root, config_path, 'closeout-plan')['actions'][0]['id'] == path.name

    git(root, 'remote', 'remove', 'archive')
    blocked = doc(root, config_path, 'closeout-plan', '--strict', expected=1)
    assert blocked['remote_error']
    assert blocked['actions'] == []
    assert blocked['blocked'][0]['reasons'] == ['REMOTE_BRANCH_UNCONFIRMED']
    assert path.is_dir()
    assert git(root, 'rev-parse', 'refs/heads/finished-tree') == spec['head']


def test_apply_reports_git_error_and_resumes_unregistered_worktree(closeout_repo, tmp_path, monkeypatch, capsys):
    root, config_path, config, head, _ = closeout_repo
    path, spec = add_worktree(root, 'finished-tree')
    config['closeout']['worktrees'] = [spec]
    put_json(config_path, config)
    approved = tmp_path / 'approved.json'
    doc(root, config_path, 'closeout-plan', '--out', str(approved))
    run = subprocess.run
    stderr = 'error: failed to remove worktree directory\nAccess is denied.\n'

    def half_remove(args, **kwargs):
        if args[:5] == ['git', '--no-optional-locks', '-c', 'core.longpaths=true', 'worktree'] and args[5] == 'remove':
            detached = tmp_path / 'detached'
            path.rename(detached)
            git(root, 'worktree', 'prune', '--expire=now')
            detached.rename(path)
            return subprocess.CompletedProcess(args, 128, b'', stderr.encode('utf-8'))
        return run(args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(subprocess, 'run', half_remove)
        assert apply_in_process(root, config_path, approved, patch) == 1
    failed = json.loads(capsys.readouterr().out)
    assert failed['diagnostics'] == [{
        'code': 'APPLY_STEP_FAILED', 'id': path.name,
        'detail': 'git worktree failed (exit 128): ' + stderr.strip(),
    }]
    assert failed['applied'] == [] and path.exists()
    assert path.name not in git(root, 'worktree', 'list', '--porcelain')
    assert git(root, 'rev-parse', 'refs/heads/finished-tree') == head

    resumed = doc(root, config_path, 'closeout-plan', '--strict', expected=1)
    assert resumed['disk_orphans'][0]['id'] == path.name
    assert resumed['actions'][0]['kind'] == 'retire_worktree'
    applied = apply_with_plan(root, config_path, tmp_path / 'resumed.json')
    assert [step['step'] for step in applied['applied'][0]['steps']] == ['remove_disk_orphan', 'remove_local_branch']
    assert not path.exists()
    assert git(root, 'for-each-ref', '--format=%(refname)', 'refs/heads/finished-tree') == ''
    assert doc(root, config_path, 'closeout-plan', '--strict')['actions'] == []


def test_strict_flags_unowned_worktree_and_accepts_declared_in_use(closeout_repo, runtime_cli):
    root, config_path, config, _, _ = closeout_repo
    path, spec = add_worktree(root, 'active-tree')
    area = path / '.artifacts/runs'
    command(path, *runtime_cli, 'enroll', '--root', str(area), '--project', str(path))
    record = register_run(path, runtime_cli, area, 'local-proof', 'evidence')
    unknown = doc(root, config_path, 'closeout-plan', '--strict', expected=1)
    assert unknown['actions'] == unknown['disk_orphans'] == []
    item, = unknown['review']
    assert (item['id'], item['reason']) == (path.name, 'unknown-worktree-ownership')
    assert item['protected_runs'] == [{
        'code': 'WORKTREE_LOCAL_RUN_RETAINED', 'run_id': 'local-proof', 'state': 'active',
        'expires_at': None, 'record': str(record),
    }]
    config['closeout']['worktrees'] = [{**spec, 'state': 'in-use'}]
    put_json(config_path, config)
    retained = doc(root, config_path, 'closeout-plan', '--strict')
    assert [(item['id'], item['disposition']) for item in retained['worktrees']] == [(path.name, 'in-use')]
    assert retained['blocked'] == retained['review'] == retained['actions'] == retained['disk_orphans'] == []


def test_only_remote_branch_requires_remote_base_inclusion(closeout_repo, tmp_path):
    root, config_path, config, base, bare = closeout_repo
    local = commit(root, '-p', base)
    git(root, 'update-ref', 'refs/heads/trunk', local)
    path, spec = add_worktree(root, 'local-merge')
    config['closeout']['worktrees'] = [spec]
    put_json(config_path, config)
    git(bare, 'fetch', str(root), 'refs/heads/local-merge:refs/heads/local-merge')
    blocked = doc(root, config_path, 'closeout-plan')
    assert blocked['actions'] == []
    assert blocked['blocked'][0]['reasons'] == ['HEAD_NOT_IN_BOTH_MAINLINES']

    git(bare, 'update-ref', '-d', 'refs/heads/local-merge')
    pending = doc(root, config_path, 'closeout-plan', '--strict', expected=1)
    assert len(pending['actions']) == 1
    assert pending['review'] == pending['disk_orphans'] == []
    assert apply_with_plan(root, config_path, tmp_path / 'local.json')['applied']
    assert not path.exists()
    assert git(root, 'for-each-ref', '--format=%(refname)', 'refs/heads/local-merge') == ''
    assert git(bare, 'rev-parse', 'refs/heads/trunk') == base
    assert doc(root, config_path, 'closeout-plan', '--strict')['actions'] == []


def test_worktree_local_runs_require_enrollment(closeout_repo, runtime_cli):
    root, config_path, config, _, _ = closeout_repo
    path, spec = add_worktree(root, 'finished-tree')
    config['closeout']['worktrees'] = [spec]
    put_json(config_path, config)
    area = path / '.artifacts/runs'
    area.mkdir(parents=True)
    unconfirmed = doc(root, config_path, 'closeout-plan', '--strict', expected=1)
    assert unconfirmed['actions'] == []
    finding, = unconfirmed['blocked'][0]['finalizers']
    assert (finding['code'], finding['path']) == ('WORKTREE_LOCAL_RUN_UNCONFIRMED', str(area))

    command(path, *runtime_cli, 'enroll', '--root', str(area), '--project', str(path))
    record = register_run(path, runtime_cli, area, 'local-proof', 'work')
    plan = doc(root, config_path, 'closeout-plan', '--strict', expected=1)
    assert plan['actions'] == plan['disk_orphans'] == []
    assert [(item['code'], item['record']) for item in plan['blocked'][0]['finalizers']] == [
        ('WORKTREE_LOCAL_RUN_RETAINED', str(record)),
    ]


def test_disk_orphan_review_reports_protected_runs(closeout_repo, runtime_cli):
    root, config_path, _, _, _ = closeout_repo
    orphan = root.parent / 'trees' / 'orphan-protected-states'
    orphan.mkdir(parents=True)
    area = orphan / '.artifacts/runs'
    command(orphan, *runtime_cli, 'enroll', '--root', str(area), '--project', str(orphan))
    cases = (
        ('unexpired', 'evidence', 'closed', '2099-01-01T00:00:00+00:00', None),
        ('permanent', 'permanent', 'closed', None, None),
        ('held-expired', 'evidence', 'closed', '2000-01-01T00:00:00+00:00', {'reason': 'keep'}),
        ('mid-delete', 'evidence', 'deleting', '2000-01-01T00:00:00+00:00', None),
        ('expired', 'evidence', 'closed', '2000-01-01T00:00:00+00:00', None),
    )
    for name, kind, state, expiry, hold in cases:
        record = register_run(orphan, runtime_cli, area, name, kind)
        value = json.loads(record.read_text(encoding='utf-8'))
        put_json(record, {**value, 'state': state, 'expires_at': expiry, 'hold': hold})

    plan = doc(root, config_path, 'closeout-plan', '--strict', expected=1)
    assert plan['actions'] == plan['blocked'] == []
    observation, = plan['disk_orphans']
    assert observation['id'] == orphan.name
    assert observation['disposition'] == 'review'
    assert {item['run_id']: item['code'] for item in observation['protected_runs']} == {
        'unexpired': 'WORKTREE_LOCAL_RUN_RETAINED',
        'permanent': 'WORKTREE_LOCAL_RUN_RETAINED',
        'held-expired': 'WORKTREE_LOCAL_RUN_RETAINED',
        'mid-delete': 'WORKTREE_LOCAL_RUN_RETAINED',
    }
