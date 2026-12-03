"""Plan closeout from declared ownership and revalidate each operation before use."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
import hashlib
import importlib.util
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

from .links import referrers
from .processes import process_references
from .releases import COMMIT_PATTERN, receipts, timestamp, value_at
from .repo import git, git_bytes, json_text, read_json, relative_path, safe_path, strip_windows_prefix, tracked_paths
from .tasks import load_tasks, tree_specs


@dataclass(frozen=True)
class GitState:
    base_ref: str
    remote: str | None
    local_refs: dict[str, str]
    remote_refs: dict[str, str] | None
    remote_error: str | None
    bare_remote: Path | None
    endpoint_hash: str | None

    @property
    def local_base(self):
        return self.local_refs.get(self.base_ref)

    @property
    def remote_base(self):
        return (self.remote_refs or {}).get(self.base_ref)


def git_state(root: Path, settings: dict, trees: dict[str, dict]) -> GitState:
    base_ref = f'refs/heads/{settings["base"]}'
    branches = {base_ref}
    branches.update(f'refs/heads/{tree["branch"]}' for tree in trees.values() if tree.get('branch'))
    for ref in branches:
        git(root, 'check-ref-format', ref)
    remote = settings.get('remote')
    if remote == '':
        remote = None
    if remote is not None and (not re.fullmatch(r'[\w.-]+', remote) or remote.startswith('-')):
        raise ValueError('invalid remote name')
    prefixes = ['refs/heads']
    tracked = set()
    if remote is not None:
        prefixes.append(f'refs/remotes/{remote}')
        tracked = {ref.replace('refs/heads/', f'refs/remotes/{remote}/', 1) for ref in branches}
    local_refs = {}
    for line in git(root, 'for-each-ref', '--format=%(refname) %(objectname)', *prefixes).stdout.splitlines():
        ref, head = line.split()
        if ref in branches or ref in tracked:
            local_refs[ref] = head
    if remote is None:
        return GitState(base_ref, remote, local_refs, {}, None, None, None)
    bare_remote, endpoint_hash = None, None
    try:
        fetch = git(root, 'remote', 'get-url', '--all', remote).stdout.splitlines()
        push = git(root, 'remote', 'get-url', '--push', '--all', remote).stdout.splitlines()
        if len(fetch) != 1 or fetch != push:
            raise ValueError('closeout needs one matching remote fetch and push endpoint')
        endpoint_hash = sha256(fetch[0].encode())
        advertised = git(root, 'ls-remote', '--refs', '--', remote, *sorted(branches)).stdout
        remote_refs = {ref: head for head, ref in (line.split('\t') for line in advertised.splitlines())}
        error = None if base_ref in remote_refs else 'remote base ref absent'
        local_endpoint = Path(fetch[0])
        if local_endpoint.is_absolute() and local_endpoint.is_dir():
            endpoint = local_endpoint.resolve()
            if git(endpoint, 'rev-parse', '--is-bare-repository').stdout.strip() == 'true':
                bare_remote = endpoint
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        remote_refs, error = None, str(exc)
    return GitState(base_ref, remote, local_refs, remote_refs, error, bare_remote, endpoint_hash)


def included(root: Path, head: str | None, state: GitState, *, require_remote: bool = True) -> bool:
    bases = (state.local_base, state.remote_base) if require_remote else (state.local_base,)
    return bool(head and re.fullmatch(COMMIT_PATTERN, head) and all(
        base and git(root, 'merge-base', '--is-ancestor', head, base, allowed=(0, 1, 128)).returncode == 0
        for base in bases
    ))


def registered_trees(root: Path) -> dict[Path, dict]:
    result = {}
    for block in git(root, 'worktree', 'list', '--porcelain', '-z').stdout.split('\0\0'):
        record = dict(field.partition(' ')[::2] for field in block.split('\0') if field)
        if record:
            result[Path(os.path.abspath(record['worktree']))] = record
    return result


def tree_inventory(path: Path) -> dict:
    args = ('-c', 'core.longpaths=true')
    changes = git(path, *args, 'status', '--porcelain=v1', '-z', '--untracked-files=all', '--no-renames').stdout
    ignored = git(path, *args, 'ls-files', '--others', '--ignored', '--exclude-standard', '--directory', '-z').stdout
    flags = git(path, *args, 'ls-files', '-v', '-z').stdout.split('\0')
    inventory = {'changes': changes.count('\0'), 'ignored': ignored.count('\0'),
                 'hidden_flags': sum(flag[:1].islower() or flag.startswith('S ') for flag in flags)}
    if os.name == 'nt' and not any(inventory.values()):
        pending = [path]
        while pending:
            directory = pending.pop()
            if disk_kind(safe_path(directory, path)) != 'directory':
                raise ValueError(f'worktree directory changed: {directory}')
            for entry in directory.iterdir():
                kind = disk_kind(entry)
                if kind == 'link':
                    raise ValueError(f'linked entry in worktree: {entry}')
                if kind == 'directory':
                    pending.append(entry)
    return inventory


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def disk_kind(path: Path) -> str | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return 'link'
    if stat.S_ISDIR(info.st_mode):
        return 'directory'
    if stat.S_ISREG(info.st_mode):
        return 'file'
    return 'special'


def stale_gitfile(root: Path, path: Path, data: bytes) -> bool:
    marker = data.decode('utf-8').removesuffix('\n').removesuffix('\r')
    if not marker.startswith('gitdir: ') or '\n' in marker or '\r' in marker or '\0' in marker:
        return False
    pointer = Path(os.path.abspath(path / marker[len('gitdir: '):]))
    common = Path(git(root, 'rev-parse', '--path-format=absolute', '--git-common-dir').stdout.strip())
    admin = common.resolve(strict=True) / 'worktrees'
    name = re.escape(path.name)
    return (pointer.parent == admin and bool(re.fullmatch(rf'{name}(?:[1-9][0-9]*)?', pointer.name))
            and disk_kind(safe_path(pointer, admin.parent)) is None)


def blob_hash(content: bytes) -> str:
    digest = hashlib.sha1(usedforsecurity=False)
    digest.update(f'blob {len(content)}\0'.encode('ascii'))
    digest.update(content)
    return digest.hexdigest()


def matches_crlf(data: bytes, expected: str) -> bool:
    normalized = data.replace(b'\r\n', b'\n')
    if b'\0' in data or b'\r' in normalized or data.count(b'\r\n') != data.count(b'\n') or normalized == data:
        return False
    return blob_hash(normalized) == expected


def verify_checkout_eol(root: Path, head: str, converted: dict[str, str]) -> None:
    if not converted:
        return
    source = f'--attr-source={head}'
    fields = git(root, source, 'check-attr', '-z', '--stdin', 'filter', 'working-tree-encoding',
                 stdin='\0'.join(converted) + '\0').stdout.rstrip('\0').split('\0')
    ambiguous_filter_names = {
        key.split('.')[1] for key in git(root, 'config', '--name-only', '--get-regexp',
                                         r'^filter\.(unset|unspecified)\.', allowed=(0, 1)).stdout.splitlines()
    }
    for name, key, value in zip(fields[::3], fields[1::3], fields[2::3], strict=True):
        if value not in {'unset', 'unspecified'} or (key == 'filter' and value in ambiguous_filter_names):
            raise ValueError(f'orphan CRLF cannot be verified with {key} set: {name}')
    for name, digest in converted.items():
        checkout = git_bytes(root, source, 'cat-file', '--filters', f'{head}:{name}').stdout
        if sha256(checkout) != digest:
            raise ValueError(f'orphan CRLF cannot be reproduced by checkout: {name}')


def orphan_inventory(root: Path, path: Path, head: str) -> dict[str, str | None]:
    if not re.fullmatch(COMMIT_PATTERN, head) or git(root, 'cat-file', '-t', head).stdout.strip() != 'commit':
        raise ValueError('orphan head must identify a commit')
    blobs, directories = {}, set()
    tree = git(root, 'ls-tree', '-r', '-z', '--full-tree', head).stdout.rstrip('\0')
    for entry in tree.split('\0') if tree else ():
        metadata, name = entry.split('\t', 1)
        mode, kind, oid = metadata.split()
        if kind == 'blob' and mode in {'100644', '100755'}:
            blobs[name] = (mode, oid)
            directories.update(parent.as_posix() for parent in Path(name).parents)

    inventory, converted = {}, {}
    pending = [path]
    while pending:
        directory = pending.pop()
        if disk_kind(safe_path(directory, path)) != 'directory':
            raise ValueError(f'orphan directory changed: {directory}')
        for entry in sorted(directory.iterdir()):
            name = entry.relative_to(path).as_posix()
            kind = disk_kind(entry)
            if kind == 'directory' and name in directories:
                inventory[name] = None
                pending.append(entry)
                continue
            if kind != 'file' or (name != '.git' and name not in blobs):
                raise ValueError(f'unrecognized orphan entry: {entry}')
            data = safe_path(entry, path).read_bytes()
            digest = sha256(data)
            if name == '.git':
                if not stale_gitfile(root, path, data):
                    raise ValueError(f'unrecognized orphan Git pointer: {entry}')
            else:
                mode, oid = blobs[name]
                executable = os.name != 'nt' and bool(entry.lstat().st_mode & stat.S_IXUSR)
                if os.name != 'nt' and executable != (mode == '100755'):
                    raise ValueError(f'orphan file mode differs from pinned head: {entry}')
                if blob_hash(data) != oid:
                    if not matches_crlf(data, oid):
                        raise ValueError(f'orphan file differs from pinned head: {entry}')
                    converted[name] = digest
            inventory[name] = digest
    verify_checkout_eol(root, head, converted)
    return dict(sorted(inventory.items()))


class RunRecords:
    """Use the shipped lifecycle implementation and verify its enrolled project root."""

    def __init__(self, project: Path, settings: dict):
        self.settings = settings
        install = Path(__file__).resolve().parents[1]
        self.script = (relative_path(project, settings['runtime']) if 'runtime' in settings
                       else relative_path(install, 'artifact_lifecycle.py'))
        self.script_digest = sha256(self.script.read_bytes())
        spec = importlib.util.spec_from_file_location('_doc_ops_lifecycle', self.script)
        if spec is None or spec.loader is None:
            raise ValueError(f'expected a Python lifecycle runtime: {self.script}')
        self.runtime = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.runtime)

    def area(self, project: Path) -> Path:
        root = relative_path(project, self.settings['root'])
        enrollment = self.runtime.configuration(root)
        if enrollment.get('layout') != 'runs' or not Path(enrollment['project']).samefile(project):
            raise ValueError('lifecycle area belongs to a different project')
        return root

    def open(self, project: Path, run_id: str):
        return self.runtime.load(self.area(project), run_id)

    def protected(self, value: dict, now: datetime) -> bool:
        state, expiry = value['state'], value['expires_at']
        hold = value['hold']
        consumers = self.runtime.consumption_state(value)
        if consumers == 'unknown' or (hold is not None and not isinstance(hold, dict)):
            raise ValueError('run hold or consumption state unconfirmed')
        unexpired = expiry is None or timestamp(expiry) > now
        return bool(hold is not None or consumers != 'ended'
                    or state in {'active', 'deleting'}
                    or (state == 'closed' and (value['kind'] == 'permanent' or unexpired)))

    def retention(self, project: Path, run_id: str, now: datetime) -> dict | None:
        try:
            receipt, _, value = self.open(project, run_id)
            if not self.protected(value, now):
                return None
            return {'code': 'MANAGED_RUN_RETAINED', 'run_id': run_id, 'state': value['state'],
                    'expires_at': value['expires_at'], 'record': str(receipt)}
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            return {'code': 'MANAGED_RUN_UNCONFIRMED', 'run_id': run_id, 'project': str(project)}

    def close_action(self, root: Path, candidate: dict, now: datetime) -> tuple[dict | None, dict]:
        run_id = candidate['id']
        report = {'id': run_id}
        try:
            record, files, value = self.open(root, run_id)
            report.update(state=value['state'], kind=value['kind'])
            kind, state = value['kind'], value['state']
            if state == 'deleted' or (kind == 'evidence' and state == 'closed'):
                return None, {**report, 'reason': 'CLOSURE_RECORDED', 'expires_at': value.get('expires_at')}
            if kind not in {'work', 'evidence'} or kind != candidate['kind'] or value['owner'] != candidate['owner']:
                return None, {**report, 'reason': 'RUN_OWNERSHIP_UNCONFIRMED'}
            if date.fromisoformat(candidate['released_on']) > now.date():
                return None, {**report, 'reason': 'RUN_RELEASE_PENDING'}
            if value.get('hold') or self.runtime.consumption_state(value) != 'ended':
                return None, {**report, 'reason': 'RUN_HELD_OR_CONSUMED'}
            if collection := self.settings.get('collection'):
                guard = relative_path(files, collection['record'])
                if guard.exists() and value_at(read_json(guard), collection['field']) != collection['complete']:
                    return None, {**report, 'reason': 'RUN_COLLECTION_PENDING', 'record': str(guard)}
            if state != 'active' and (kind != 'work' or self.runtime.evaluate(value, files, now) != 'due'):
                return None, {**report, 'reason': 'RUN_STATE_UNCONFIRMED'}
            inventory = self.runtime.data_inventory(files, value)
            options = ['--discard-work'] if kind == 'work' else ['--days', str(self.settings['retention_days'])]
            action = {**report, 'kind': 'close_run', 'group_kind': kind, 'record': str(record),
                      'runtime_sha256': self.script_digest,
                      'record_sha256': sha256(record.read_bytes()), 'inventory_sha256': sha256(json_text(inventory).encode()),
                      'arguments': ['close', '--group', run_id, *options], 'basis': candidate['reason']}
            return action, report
        except (AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
            return None, {**report, 'reason': 'RUN_UNCONFIRMED', 'detail': str(exc)}

    def close(self, root: Path, action: dict) -> dict:
        if sha256(self.script.read_bytes()) != action['runtime_sha256']:
            raise RuntimeError('lifecycle runtime changed before close')
        output_root = relative_path(root, self.settings['root'])
        result = subprocess.run(
            [sys.executable, '-B', '-X', 'utf8', str(self.script), *action['arguments'],
             '--root', str(output_root)], cwd=root, check=False, capture_output=True, encoding='utf-8', timeout=60,
        )
        if result.returncode:
            detail = result.stderr.strip() or result.stdout.strip()
            raise RuntimeError(f'lifecycle close failed for {action["id"]} (exit {result.returncode}): {detail}')
        _, _, value = self.open(root, action['id'])
        expected = 'deleted' if action['group_kind'] == 'work' else 'closed'
        if value['state'] != expected:
            raise RuntimeError(f'lifecycle did not reach {expected} for {action["id"]}')
        return {'state': value['state'], 'expires_at': value['expires_at']}


def local_run_finalizers(path: Path, now: datetime, runs: RunRecords | None) -> list[dict]:
    name = runs.settings['root'] if runs else '.artifacts/runs'
    try:
        area = relative_path(path, name)
        if disk_kind(area) is None:
            return []
        runs = runs or RunRecords(path, {'root': name})
        entries = sorted(runs.area(path).iterdir())
    except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError) as error:
        return [{'code': 'WORKTREE_LOCAL_RUN_UNCONFIRMED', 'path': str(path / name), 'detail': str(error)}]
    reports = []
    for entry in entries:
        if entry.name in {'.lifecycle.json', '.lock'}:
            continue
        try:
            if disk_kind(entry) != 'directory':
                raise ValueError('expected a run directory')
            receipt, _, value = runs.runtime.load(area, entry.name)
            if runs.protected(value, now):
                reports.append({'code': 'WORKTREE_LOCAL_RUN_RETAINED', 'run_id': entry.name,
                                'state': value['state'], 'expires_at': value['expires_at'], 'record': str(receipt)})
        except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError) as error:
            reports.append({'code': 'WORKTREE_LOCAL_RUN_UNCONFIRMED', 'path': str(entry), 'detail': str(error)})
    return reports


def normalized_path(value: Path) -> Path:
    text = str(strip_windows_prefix(value.resolve()))
    return Path(os.path.normcase(os.path.normpath(text)))


def same_path(left: Path, right: Path) -> bool:
    if left.exists() and right.exists():
        try:
            return left.samefile(right)
        except OSError:
            return False
    return normalized_path(left) == normalized_path(right)


def preview_source(record: Path, root: Path, checkouts: set[Path]) -> Path:
    saved = read_json(safe_path(record, root))
    if 'source_root' in saved:
        source = saved['source_root']
    else:
        owner = Path(saved['owner_path'])
        if not owner.is_absolute():
            raise ValueError('preview owner path must be absolute')
        if any(same_path(owner, checkout) for checkout in checkouts):
            return owner.resolve()
        receipt = read_json(safe_path(owner, root))
        if saved.get('process') is not None and saved['process'] != receipt.get('process'):
            raise ValueError('preview owner receipt has changed')
        source = receipt['source_root']
    path = Path(source)
    if not path.is_absolute() or not path.is_dir():
        raise ValueError('preview source directory cannot be confirmed')
    return path.resolve(strict=True)


def tree_finalizers(root, path, tree, runs, now, active_owners, settings, checkouts, *, retired_and_absent: bool) -> list[dict]:
    blocked = []
    if active_owners or (tree['state'] != 'retiring' and not retired_and_absent):
        blocked.append({'code': 'TASK_OR_WORKTREE_RETAINED', 'state': tree['state'], 'tasks': active_owners})
    bindings = tree.get('thread_bindings')
    if bindings is None:
        blocked.append({'code': 'THREAD_BINDINGS_UNCONFIRMED'})
    elif pending := [binding['id'] for binding in bindings if binding['state'] != 'settled']:
        blocked.append({'code': 'THREAD_UNSETTLED', 'bindings': pending})
    if tree['state'] in {'retiring', 'retired'} and tree.get('consumers_checked') is not True:
        blocked.append({'code': 'CONSUMERS_UNCONFIRMED'})
    if retired_and_absent:
        return blocked
    for binding in tree.get('runs', []):
        project = {'primary': root, 'worktree': path}[binding['location']]
        retained = (runs.retention(project, binding['id'], now) if runs else
                    {'code': 'MANAGED_RUN_UNCONFIRMED', 'run_id': binding['id']})
        if retained:
            blocked.append(retained)
    if tree['state'] == 'retiring':
        if disk_kind(path) == 'directory' and settings.get('inspect_windows_processes'):
            observed = process_references([path])
            if not observed['checked'] or observed['matches']:
                blocked.append({'code': 'WORKTREE_PROCESS_CHECK', **observed})
        for pattern in settings.get('preview_registries', []):
            for record in sorted(root.glob(pattern)):
                try:
                    source = preview_source(record, root, checkouts)
                    normalized = normalized_path(source)
                    if normalized.is_relative_to(normalized_path(path)) or same_path(source, path):
                        blocked.append({'code': 'WORKTREE_PREVIEW_REGISTERED', 'record': str(record)})
                    elif not any(normalized.is_relative_to(normalized_path(checkout)) for checkout in checkouts):
                        raise ValueError('preview source is outside registered worktrees')
                except (OSError, RuntimeError, ValueError, KeyError, TypeError):
                    blocked.append({'code': 'WORKTREE_PREVIEW_SOURCE_UNCONFIRMED', 'record': str(record)})
    return blocked


def inspect_tree(root: Path, path: Path, tree: dict, records: dict[Path, dict], state: GitState,
                 runs: RunRecords | None, now: datetime, active_owners: list[str], settings: dict, disk: str | None,
                 local_runs: list[dict]) -> dict:
    record = records.get(path)
    branch = tree.get('branch')
    ref = f'refs/heads/{branch}' if branch else None
    local, remote = state.local_refs.get(ref), (state.remote_refs or {}).get(ref)
    tracking = state.local_refs.get(f'refs/remotes/{state.remote}/{branch}') if branch and state.remote else None
    head = record['HEAD'] if record else tree.get('head')
    observation = {'id': tree['id'], 'path': str(path), 'branch': branch, 'head': head, 'registered': bool(record),
                   'local_branch_tip': local, 'remote_branch_tip': remote, 'tracking_tip': tracking,
                   'reason': tree['reason']}
    absent = not record and disk is None and local is None and remote is None and tracking is None
    retired_and_absent = absent and (not ref or state.remote_refs is not None) and tree['state'] == 'retired'
    correct_identity = ((not record or record.get('branch') == ref)
                        and (not tree.get('head') or head == tree['head'])
                        and (not record or not ref or local == head))
    if (tree['state'] == 'in-use' and record and disk == 'directory' and correct_identity
            and not ({'prunable', 'bare'} & record.keys())):
        return {**observation, 'disposition': 'in-use'}

    finalizers = tree_finalizers(root, path, tree, runs, now, active_owners, settings, set(records),
                                 retired_and_absent=retired_and_absent) + local_runs
    reasons = [item['code'] for item in finalizers]
    if retired_and_absent:
        if reasons:
            return {**observation, 'disposition': 'blocked', 'reasons': sorted(set(reasons)), 'finalizers': finalizers}
        return {**observation, 'disposition': 'already_absent'}
    if any(other != path and other.is_relative_to(path) for other in records):
        reasons.append('WORKTREE_CONTAINS_REGISTERED_TREE')
    inventory = None
    orphan_sha256 = None
    try:
        if record and disk == 'directory' and not ({'locked', 'prunable', 'bare'} & record.keys()):
            inventory = tree_inventory(path)
            if any(inventory.values()):
                reasons.append('WORKTREE_HAS_LOCAL_CONTENT')
        elif not record and disk == 'directory' and not reasons and tree.get('head'):
            orphan_sha256 = sha256(json_text(orphan_inventory(root, path, head)).encode())
        elif record or disk is not None:
            reasons.append('WORKTREE_REGISTRATION_UNCONFIRMED')
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        code = 'WORKTREE_INVENTORY_UNCONFIRMED' if record else 'ORPHAN_CONTENT_UNCONFIRMED'
        finalizers.append({'code': code, 'detail': str(error)})
        reasons.append(code)
    if not correct_identity:
        reasons.append('WORKTREE_IDENTITY_CHANGED')
    if tree['state'] == 'retiring' and not tree.get('head'):
        reasons.append('WORKTREE_HEAD_UNPINNED')
    if ref and (ref == state.base_ref or any(r.get('branch') == ref for p, r in records.items() if p != path)):
        reasons.append('BRANCH_IN_USE')
    if ref and any(tip not in (None, head) for tip in (local, remote, tracking)):
        reasons.append('BRANCH_TIP_UNCONFIRMED')
    if state.remote_refs is None:
        reasons.append('REMOTE_BRANCH_UNCONFIRMED')
    if absent and not reasons:
        return {**observation, 'disposition': 'already_absent'}
    if not included(root, head, state, require_remote=remote is not None):
        reasons.append('HEAD_NOT_IN_BOTH_MAINLINES' if remote else 'HEAD_NOT_IN_LOCAL_MAINLINE')
    diff = None
    if head and re.fullmatch(COMMIT_PATTERN, head) and state.remote_base:
        comparison = git(root, 'rev-list', '--left-right', '--count', f'{head}...{state.remote_base}', allowed=(0, 128))
        if comparison.returncode == 0:
            ahead, behind = map(int, comparison.stdout.split())
            diff = {'ahead': ahead, 'behind': behind}
    return {**observation, 'inventory': inventory, 'orphan_sha256': orphan_sha256,
            'diff_vs_remote_base': diff, 'finalizers': finalizers,
            'reasons': sorted(set(reasons)), 'disposition': 'blocked' if reasons else 'retiring'}


def handoff_action(root: Path, candidate: dict, verified_runs: dict, state: GitState) -> tuple[dict | None, dict | None]:
    name = candidate['path']
    path = relative_path(root, name)
    if not path.exists():
        return None, None
    references = referrers(root, name)
    digest = sha256(path.read_bytes()) if path.is_file() else None
    reasons = []
    if not digest or digest != candidate['sha256'] or name in tracked_paths(root):
        reasons.append('HANDOFF_CONTENT_UNCONFIRMED')
    if references:
        reasons.append('HANDOFF_STILL_REFERENCED')
    release = verified_runs.get((candidate['run_id'], candidate['action'], candidate['saved_commit']))
    if release is None:
        reasons.append('HANDOFF_RELEASE_UNCONFIRMED')
    if not included(root, candidate['saved_commit'], state):
        reasons.append('HANDOFF_SAVE_UNCONFIRMED')
    if reasons:
        return None, {'id': name, 'reason': 'HANDOFF_EXIT_UNCONFIRMED', 'checks': reasons, 'references': references}
    return {'kind': 'remove_stale_handoff', 'id': name, 'sha256': digest, 'saved_commit': candidate['saved_commit'],
            'release_run': release.run_id, 'release_action': release.action, 'release_pid': release.pid,
            'release_finished_at': release.finished_at, 'basis': candidate['reason']}, None


def release_directories(root: Path, policy: dict, latest) -> tuple[list[dict], list[dict]]:
    registry = read_json(relative_path(root, policy['path']))
    if registry.get('version') != policy['schema_version']:
        raise ValueError('unsupported release directory registry')
    directory = relative_path(root, policy['directories'])
    current = latest.product_commit[:policy['revision_prefix_length']]
    previous = registry[policy['rollback_field']]
    rollback = safe_path(Path(previous), directory).name if previous else None
    kept, review = [], []
    for path in sorted(directory.iterdir()):
        if not re.fullmatch(policy['dir_pattern'], path.name):
            continue
        record = {'id': path.name, 'path': str(path)}
        if path.name == current:
            kept.append({**record, 'reason': 'current'})
        elif path.name == rollback:
            kept.append({**record, 'reason': 'rollback'})
        elif path.is_symlink() or path.is_junction() or path.name not in registry[policy['registry_field']]:
            review.append({**record, 'reason': 'unknown-ownership'})
        else:
            kept.append({**record, 'reason': 'registered-release'})
    return kept, review


def worktree_directory(root: Path, configured: str) -> Path:
    configured = Path(configured)
    if configured.is_absolute():
        raise ValueError('worktree root must be relative to the checkout')
    directory = safe_path(root / configured, root.parent)
    if directory.is_relative_to(root):
        raise ValueError('worktree root overlaps the primary checkout')
    return directory


def tree_path(root: Path, directory: Path, tree_id: str) -> Path:
    path = directory / tree_id
    if path.parent != directory or path == directory:
        raise ValueError(f'invalid worktree path: {path}')
    if path == root or root.is_relative_to(path) or path.is_relative_to(root):
        raise ValueError('retirement candidate overlaps the primary checkout')
    return path


def plan(root: Path, config: dict, *, strict: bool = False) -> dict:
    settings = config.get('closeout', {})
    trees = tree_specs(settings)
    tasks, errors = load_tasks(root, config['tasks'], trees)
    if errors:
        return {'ok': False, 'diagnostics': errors}
    now = datetime.now(timezone.utc)
    state = git_state(root, config['git'], trees)
    records = registered_trees(root)
    if next(iter(records), None) != root:
        raise ValueError('closeout must start from the primary checkout')
    configured_directory = config['git'].get('worktree_root')
    directory = worktree_directory(root, configured_directory) if configured_directory is not None else None
    if trees and directory is None:
        raise ValueError('git.worktree_root is required for declared worktrees')
    runs = RunRecords(root, settings['runs']) if 'runs' in settings else None
    verified = receipts(root, config['entry'])
    actions, blocked, observations, retained, review, disk_orphans = [], [], [], [], [], []
    known_paths = {root}
    for tree in trees.values():
        path = tree_path(root, directory, tree['id'])
        if path in known_paths:
            raise ValueError(f'duplicate worktree path: {path}')
        known_paths.add(path)
        disk = disk_kind(path)
        local_runs = (local_run_finalizers(path, now, runs)
                      if disk == 'directory' and (tree['state'] == 'retiring' or path not in records) else [])
        active = sorted(task.id for task in tasks.values()
                        if task.worktree == tree['id'] and task.status not in config['tasks']['finished_states'])
        seen = inspect_tree(root, path, tree, records, state, runs, now, active, settings, disk, local_runs)
        observations.append(seen)
        if path not in records and disk is not None:
            disk_orphans.append({'id': tree['id'], 'path': str(path), 'kind': disk,
                                 'disposition': seen['disposition'], 'protected_runs': local_runs})
        if seen['disposition'] == 'blocked':
            blocked.append({'id': tree['id'], 'reasons': seen['reasons'], 'finalizers': seen['finalizers']})
        elif seen['disposition'] == 'retiring':
            actions.append({'kind': 'retire_worktree', 'id': tree['id'], 'proof': seen,
                            'local_base': state.local_base, 'remote_base': state.remote_base,
                            'remote_endpoint_sha256': state.endpoint_hash,
                            'bare_remote': str(state.bare_remote) if state.bare_remote else None})
    for path, record in sorted(records.items()):
        if path not in known_paths:
            local_runs = local_run_finalizers(path, now, runs) if disk_kind(path) == 'directory' else []
            review.append({'id': path.name, 'path': str(path), 'head': record.get('HEAD'),
                           'branch': record.get('branch'), 'reason': 'unknown-worktree-ownership',
                           'protected_runs': local_runs})
    if directory is not None and disk_kind(directory) is not None:
        for path in sorted(directory.iterdir()):
            if path in known_paths or path in records:
                continue
            disk = disk_kind(path)
            if disk in {'directory', 'link'}:
                local_runs = local_run_finalizers(path, now, runs) if disk == 'directory' else []
                orphan = {'id': path.name, 'path': str(path), 'kind': disk, 'protected_runs': local_runs,
                          'disposition': 'review', 'reason': 'unknown-worktree-ownership'}
                disk_orphans.append(orphan)
    verified_keys = {(run.run_id, run.action, run.product_commit): run for run in verified}
    for handoff in settings.get('handoffs', []):
        action, pending = handoff_action(root, handoff, verified_keys, state)
        if action:
            actions.append(action)
        if pending:
            review.append(pending)
    pending_runs = False
    if runs:
        candidates = {item['id']: item for item in settings['runs'].get('release', [])}
        if len(candidates) != len(settings['runs'].get('release', [])):
            raise ValueError('duplicate run release declaration')
        for candidate in sorted(candidates.values(), key=lambda item: item['id']):
            action, keep = runs.close_action(root, candidate, now)
            if action:
                actions.append(action)
            elif keep['reason'] != 'CLOSURE_RECORDED':
                retained.append(keep)
                pending_runs = True
        locations = {binding['id']: tree_path(root, directory, tree['id'])
                     for tree in trees.values() for binding in tree.get('runs', [])
                     if binding['location'] == 'worktree'}
        for run_id in sorted({run for task in tasks.values() for run in task.managed_runs} - candidates.keys()):
            if keep := runs.retention(locations.get(run_id, root), run_id, now):
                retained.append(keep)
    if policy := settings.get('retention'):
        if not verified:
            raise ValueError('cannot classify release directories without a verified current receipt')
        keep, unknown = release_directories(root, policy, verified[0])
        retained.extend(keep)
        review.extend(unknown)
    return {
        'ok': not (strict and (state.remote_refs is None or actions or blocked or review or disk_orphans or pending_runs
                              or any(item.get('code') == 'MANAGED_RUN_UNCONFIRMED' for item in retained))),
        'schema_version': 1, 'repo': str(root), 'config_sha256': sha256(json_text(config).encode()),
        'head': git(root, 'rev-parse', 'HEAD').stdout.strip(), 'local_base': state.local_base,
        'remote_base': state.remote_base, 'remote_error': state.remote_error,
        'remote_endpoint_sha256': state.endpoint_hash,
        'actions': actions, 'blocked': blocked, 'worktrees': observations, 'retained': retained, 'review': review,
        'disk_orphans': disk_orphans,
    }


@contextmanager
def apply_lock(root: Path):
    common = Path(git(root, 'rev-parse', '--path-format=absolute', '--git-common-dir').stdout.strip()).resolve(strict=True)
    lock = safe_path(common / 'doc-ops-apply.lock', common)
    with lock.open('a+b') as stream:
        stream.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def remove_orphan(root: Path, directory: Path, path: Path, proof: dict) -> None:
    if any(registered.is_relative_to(path) for registered in registered_trees(root)):
        raise RuntimeError(f'orphan contains a registered worktree: {path}')
    inventory = orphan_inventory(root, path, proof['head'])
    if sha256(json_text(inventory).encode()) != proof['orphan_sha256']:
        raise RuntimeError(f'orphan contents changed before retirement: {path}')
    names = sorted(inventory.keys() - {'.git'}, reverse=True)
    if '.git' in inventory:
        names.append('.git')
    for name in names:
        entry = safe_path(path / name, directory)
        digest = inventory[name]
        if digest is None and disk_kind(entry) == 'directory':
            entry.rmdir()
        elif digest is not None and disk_kind(entry) == 'file' and sha256(entry.read_bytes()) == digest:
            try:
                entry.unlink()
            except PermissionError:
                if (os.name != 'nt' or disk_kind(safe_path(entry, directory)) != 'file'
                        or sha256(entry.read_bytes()) != digest):
                    raise
                info = entry.lstat()
                if not info.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY:
                    raise
                if info.st_nlink != 1:
                    raise RuntimeError(f'cannot remove read-only orphan with multiple hard links: {entry}') from None
                entry.chmod(stat.S_IWRITE)
                entry.unlink()
        else:
            raise RuntimeError(f'orphan entry changed before removal: {entry}')
    safe_path(path, directory).rmdir()


def retire(root: Path, config: dict, action: dict, completed: list[dict]) -> None:
    proof = action['proof']
    directory = worktree_directory(root, config['git']['worktree_root'])
    path = safe_path(tree_path(root, directory, action['id']), directory)
    branch = proof['branch']
    specs = tree_specs(config['closeout'])
    state = git_state(root, config['git'], specs)
    ref = f'refs/heads/{branch}' if branch else None
    tracking = f'refs/remotes/{state.remote}/{branch}' if branch and state.remote else None

    def verify_refs(state: GitState) -> None:
        if state.remote_refs is None:
            raise RuntimeError(f'remote branch could not be verified: {state.remote_error}')
        if (state.local_base != action['local_base'] or state.remote_base != action['remote_base']
                or state.endpoint_hash != action['remote_endpoint_sha256']
                or state.local_refs.get(ref) != proof['local_branch_tip']
                or (state.remote_refs or {}).get(ref) != proof['remote_branch_tip']
                or state.local_refs.get(tracking) != proof['tracking_tip']
                or (str(state.bare_remote) if state.bare_remote else None) != action['bare_remote']):
            raise RuntimeError('mainline or branch changed before retirement')

    verify_refs(state)
    if proof['registered']:
        records = registered_trees(root)
        record = records.get(path)
        if (not record or record.get('HEAD') != proof['head'] or record.get('branch') != ref
                or {'locked', 'prunable', 'bare'} & record.keys()
                or any(other != path and other.is_relative_to(path) for other in records)
                or tree_inventory(path) != proof['inventory']):
            raise RuntimeError('registered worktree changed before retirement')
        git(root, '-c', 'core.longpaths=true', 'worktree', 'remove', '--', str(path))
        if disk_kind(path) is not None or path in registered_trees(root):
            raise RuntimeError('worktree still present after removal')
        completed.append({'step': 'remove_worktree', 'path': str(path)})
    elif proof['orphan_sha256']:
        remove_orphan(root, directory, path, proof)
        completed.append({'step': 'remove_disk_orphan', 'path': str(path)})
    elif disk_kind(path) is not None or path in registered_trees(root):
        raise RuntimeError('worktree appeared before branch retirement')
    if branch is None:
        return
    if completed:
        state = git_state(root, config['git'], specs)
        verify_refs(state)
    head = proof['head']
    if proof['remote_branch_tip']:
        if state.bare_remote:
            git(state.bare_remote, 'update-ref', '--stdin',
                stdin=f'verify {state.base_ref} {state.remote_base}\ndelete {ref} {head}\n')
        else:
            git(root, 'push', f'--force-with-lease={ref}:{head}', '--', state.remote, f':{ref}')
        completed.append({'step': 'remove_remote_branch', 'ref': ref})
    if proof['local_branch_tip']:
        if any(record.get('branch') == ref for record in registered_trees(root).values()):
            raise RuntimeError('branch is checked out')
        git(root, 'update-ref', '--stdin',
            stdin=f'verify {state.base_ref} {state.local_base}\ndelete {ref} {head}\n')
        completed.append({'step': 'remove_local_branch', 'ref': ref})
    if proof['tracking_tip']:
        tracked_tip = git(root, 'show-ref', '--verify', '--hash', tracking, allowed=(0, 128))
        if tracked_tip.stdout.strip() not in ('', head):
            raise RuntimeError('tracking ref changed')
        if tracked_tip.returncode == 0:
            git(root, 'update-ref', '-d', tracking, head)
            completed.append({'step': 'remove_tracking_ref', 'ref': tracking})
    after = git_state(root, config['git'], specs)
    if after.remote_refs is None:
        raise RuntimeError(f'branch exit could not be verified: {after.remote_error}')
    if ref in after.local_refs or ref in after.remote_refs or tracking in after.local_refs:
        raise RuntimeError('branch exit could not be verified')


def apply(root: Path, config: dict, approved: dict) -> dict:
    applied = []
    with apply_lock(root):
        current = plan(root, config)
        if current != approved:
            return {'ok': False, 'diagnostics': [{'code': 'PLAN_STALE'}, *current.get('diagnostics', [])],
                    'applied': applied}
        if not current['ok']:
            return current
        for action in current['actions']:
            steps = []
            try:
                rechecked = plan(root, config)
                if not rechecked['ok'] or action not in rechecked['actions']:
                    return {'ok': False, 'diagnostics': [{'code': 'PLAN_STALE', 'id': action['id']}], 'applied': applied}
                if action['kind'] == 'retire_worktree':
                    retire(root, config, action, steps)
                elif action['kind'] == 'remove_stale_handoff':
                    path = relative_path(root, action['id'])
                    if sha256(path.read_bytes()) != action['sha256']:
                        raise RuntimeError('handoff content changed')
                    path.unlink()
                    steps.append({'step': 'unlink_handoff', 'path': str(path)})
                else:
                    observed = RunRecords(root, config['closeout']['runs']).close(root, action)
                    steps.append({'step': 'close_registered_run', **observed})
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
                return {'ok': False, 'applied': applied, 'partial': steps,
                        'diagnostics': [{'code': 'APPLY_STEP_FAILED', 'id': action['id'], 'detail': str(error)}]}
            applied.append({'kind': action['kind'], 'id': action['id'], 'steps': steps})
    return {'ok': True, 'applied': applied, 'blocked': current['blocked'], 'review': current['review']}
