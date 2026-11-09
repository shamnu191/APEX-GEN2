#!/usr/bin/env python3
"""Optionally update one clean local Git checkout from its configured upstream.

This tool never imports Flask, reads .env, connects to PostgreSQL, pushes code,
or starts the application. --check reads cached Git state without fetching.
An extracted ZIP may use --repo to target the user's existing Git checkout.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import tempfile


class SyncStopped(Exception):
    """A safe, user-facing reason to stop automatic synchronization."""


_REPOSITORY_OVERRIDES = (
    'GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR', 'GIT_INDEX_FILE',
    'GIT_OBJECT_DIRECTORY', 'GIT_ALTERNATE_OBJECT_DIRECTORIES', 'GIT_NAMESPACE',
)
_RUNTIME_DIRECTORIES = {
    '.git', '.venv', 'venv', 'instance', 'uploads', 'storage', 'runtime',
    'data', 'apex_db_backups', 'backups', 'backup', '__pycache__',
}
_SECRET_NAMES = {'id_rsa', 'id_ed25519', 'credentials.json', 'secrets.json'}
_PRIVATE_SUFFIXES = {'.dump', '.backup', '.bak', '.db', '.sqlite', '.sqlite3', '.key', '.p12', '.pfx'}


def _label(value: str | Path) -> str:
    # Do not let unusual local file/ref names inject terminal control sequences.
    return ''.join(c if c.isprintable() else '?' for c in str(value))[:500]


class Git:
    def __init__(self, directory: Path, hooks_folder: Path):
        self.directory = directory
        self.hooks_folder = hooks_folder
        self.executable = shutil.which('git')
        if not self.executable:
            raise SyncStopped('Git was not found. Install Git for Windows or use GitHub Desktop, then retry.')
        if any(os.environ.get(name) for name in _REPOSITORY_OVERRIDES):
            raise SyncStopped('A Git repository override is set in this terminal. Open a normal terminal and retry; no repository was selected automatically.')
        self.environment = {**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'GIT_OPTIONAL_LOCKS': '0'}

    def run(self, *arguments: str, required: bool = True, error: str = ''):
        try:
            result = subprocess.run(
                [self.executable, '-C', str(self.directory), '-c', 'color.ui=false',
                 '-c', 'core.hooksPath=' + str(self.hooks_folder), *arguments],
                cwd=self.directory, env=self.environment, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                encoding='utf-8', errors='replace', timeout=60, check=False,
            )
        except subprocess.TimeoutExpired:
            raise SyncStopped('Git timed out. Check the connection or Git credentials, then retry. No automatic reset or cleanup was attempted.') from None
        except OSError:
            raise SyncStopped('Git could not be started. Check that Git is installed and the selected folder is accessible.') from None
        if required and result.returncode:
            # Git/network diagnostics may contain credential-bearing remote URLs.
            # Never echo raw stdout/stderr or the remote's URL from this helper.
            raise SyncStopped(error or 'Git could not complete the requested check. Review this checkout in GitHub Desktop or run git status locally.')
        return result

    def read(self, *arguments: str, error: str = '') -> str:
        return self.run(*arguments, error=error).stdout.strip()


def _clean_checkout(git: Git) -> None:
    for name in ('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-merge', 'rebase-apply', 'sequencer'):
        path = Path(git.read('rev-parse', '--git-path', name))
        if not path.is_absolute():
            path = git.directory / path
        if path.exists():
            raise SyncStopped('A merge, rebase or other Git operation is unfinished. Resolve it in Git first; this helper will not reset, abort or overwrite it.')
    status = git.read('status', '--porcelain=v1', '-z', '--untracked-files=all', '--ignore-submodules=none')
    if status:
        raise SyncStopped('This checkout has uncommitted changes or untracked files. Review git status and preserve or commit your work first. This helper will not stash, delete or overwrite it.')


def _protected_path(name: str) -> bool:
    path = PurePosixPath(name)
    parts = [part.casefold() for part in path.parts]
    leaf = parts[-1] if parts else ''
    if '\ufffd' in name or any(part in _RUNTIME_DIRECTORIES for part in parts):
        return True
    if (leaf == '.env' or leaf.startswith('.env.')) and leaf != '.env.example':
        return True
    return leaf in _SECRET_NAMES or path.suffix.casefold() in _PRIVATE_SUFFIXES


def _protect_local_files(git: Git, before: str, target: str) -> None:
    changed = [p for p in git.run('diff', '--name-only', '--no-renames', '-z', before, target, '--').stdout.split('\0') if p]
    blocked = [p for p in changed if _protected_path(p)]
    # Git normally ignores these paths in `status`, and checkout can overwrite
    # ignored files. A compact directory listing protects custom ignored runtime
    # locations too, without traversing every virtual-environment file in Python.
    ignored = [p.rstrip('/').casefold() for p in git.run(
        'ls-files', '--others', '--ignored', '--exclude-standard', '--directory', '--no-empty-directory', '-z'
    ).stdout.split('\0') if p]
    for name in changed:
        key = name.casefold()
        if any(key == p or key.startswith(p + '/') or p.startswith(key + '/') for p in ignored):
            blocked.append(name)
    if blocked:
        # Names are enough to diagnose the refusal. File contents are never read.
        sample = ', '.join(_label(p) for p in sorted(set(blocked))[:5])
        raise SyncStopped('Incoming tracked changes touch protected runtime/secret files or existing ignored local files: '
                          + sample + '. Keep these local files intact and review the repository changes manually. No code update was applied.')


def _branch(git: Git) -> str:
    return git.read('symbolic-ref', '--quiet', '--short', 'HEAD',
                    error='This checkout has a detached HEAD. Select the intended development branch in Git first; no branch was guessed or switched.')


def _state(git: Git, upstream_ref: str) -> tuple[str, str, int, int]:
    head = git.read('rev-parse', '--verify', 'HEAD^{commit}')
    target = git.read('rev-parse', '--verify', upstream_ref + '^{commit}',
                      error='The configured upstream is unavailable. Check the intended repository and tracked branch in GitHub Desktop; this helper will not choose one.')
    counts = git.read('rev-list', '--left-right', '--count', head + '...' + target).split()
    if len(counts) != 2 or not all(value.isdigit() for value in counts):
        raise SyncStopped('Git returned an unrecognized branch comparison. No update was applied.')
    return head, target, int(counts[0]), int(counts[1])


def _sync(selected: Path, helper_folder: Path, *, check: bool) -> int:
    print('[HELPER FOLDER] ' + _label(helper_folder))
    print('[SELECTED FOLDER] ' + _label(selected))
    if not selected.is_dir():
        raise SyncStopped('The selected folder does not exist. Choose the office Git checkout, not an extracted ZIP or an unrelated folder.')
    # A normal fast-forward can execute post-merge/reference hooks. Prevent
    # those side effects for this operation without changing any Git config.
    with tempfile.TemporaryDirectory(prefix='apex-code-sync-hooks-') as hooks_folder:
        return _sync_checkout(Git(selected, Path(hooks_folder)), selected, check=check)


def _sync_checkout(git: Git, selected: Path, *, check: bool) -> int:
    inside = git.run('rev-parse', '--is-inside-work-tree', required=False)
    if inside.returncode or inside.stdout.strip() != 'true':
        raise SyncStopped('This folder is not a Git working tree. A ZIP folder cannot pull updates. In GitHub Desktop check Repository > Show in Explorer, or pass --repo with your existing checkout folder.')
    top = Path(git.read('rev-parse', '--show-toplevel')).resolve()
    git.directory = top
    print('[GIT ROOT] ' + _label(top))
    branch = _branch(git)
    print('[BRANCH] ' + _label(branch))
    remote = git.run('config', '--get', 'branch.' + branch + '.remote', required=False).stdout.strip()
    merge_ref = git.run('config', '--get', 'branch.' + branch + '.merge', required=False).stdout.strip()
    if not remote or not merge_ref or remote == '.' or remote not in git.read('remote').splitlines():
        raise SyncStopped('This branch has no usable configured remote upstream. Select and track the correct development branch in GitHub Desktop first; no remote or branch was changed.')
    if not merge_ref.startswith('refs/heads/') or git.run('check-ref-format', merge_ref, required=False).returncode:
        raise SyncStopped('The configured upstream source is not one valid refs/heads branch. Review this branch configuration; no reference was guessed or changed.')
    upstream_result = git.run('rev-parse', '--symbolic-full-name', '@{upstream}', required=False)
    upstream_ref = upstream_result.stdout.strip() if upstream_result.returncode == 0 else ''
    if not upstream_ref:
        # A single-branch clone can retain a narrow remote.fetch mapping after
        # another tracked branch is selected. Use only its explicit remote and
        # merge branch; do not guess origin/main or rewrite that mapping.
        upstream_ref = 'refs/remotes/' + remote + '/' + merge_ref[len('refs/heads/'):]
    if not upstream_ref.startswith('refs/remotes/') or git.run('check-ref-format', upstream_ref, required=False).returncode:
        raise SyncStopped('The upstream destination is not one valid remote-tracking reference. Review Git configuration before updating; local branch references will not be fetched into.')
    if git.run('symbolic-ref', '--quiet', upstream_ref, required=False).returncode == 0:
        raise SyncStopped('The upstream destination is a symbolic reference. Configure a concrete development branch before updating.')
    print('[UPSTREAM] ' + _label(upstream_ref[len('refs/remotes/'):]))
    print('[UPSTREAM SOURCE] ' + _label(merge_ref))
    _clean_checkout(git)
    original_head = git.read('rev-parse', '--verify', 'HEAD^{commit}')
    if check:
        print('[CHECK ONLY] Using cached tracking information; no fetch, code update, application or database action.')
    else:
        print('[FETCH] Reading the configured upstream remote; no push is performed.')
        git.run('fetch', '--no-tags', '--no-recurse-submodules', '--no-write-fetch-head', '--refmap=',
                '--', remote, merge_ref + ':' + upstream_ref,
                error='Fetch failed. Check connectivity and sign-in using GitHub Desktop or your configured Git credential manager. Raw remote diagnostics are hidden because they may contain credentials. Local code was not updated.')
    if _branch(git) != branch or git.read('rev-parse', '--verify', 'HEAD^{commit}') != original_head:
        raise SyncStopped('The branch or commit changed during this check. Close other Git operations and retry; no update was applied by this helper.')
    _clean_checkout(git)
    head, target, ahead, behind = _state(git, upstream_ref)
    print('[LOCAL COMMIT] ' + head)
    print('[UPSTREAM COMMIT] ' + target)
    print(f'[COMPARISON] Local ahead: {ahead}; local behind: {behind}.')
    if ahead and behind:
        raise SyncStopped('The branches have diverged. Review both sets of commits in GitHub Desktop. This helper will not create a merge commit, rebase, force-pull or discard either side.')
    if ahead:
        raise SyncStopped('This checkout has local commits that are not on its upstream. Review them on the correct PC/branch. This helper never pushes or discards local commits.')
    if not behind:
        print('[OK] Local code matches ' + ('the cached upstream commit.' if check else 'the fetched upstream commit.'))
        return 0
    _protect_local_files(git, head, target)
    if check:
        print('[PENDING] A fast-forward update is available in cached tracking data. Run this helper without --check to fetch and apply it.')
        return 3
    _clean_checkout(git)
    git.run('merge', '--ff-only', '--no-edit', '--no-autostash', '--', target,
            error='Git refused the fast-forward update. Review git status before retrying; no reset, stash, cleanup or merge commit was requested.')
    if git.read('rev-parse', '--verify', 'HEAD^{commit}') != target or _branch(git) != branch:
        raise SyncStopped('Git did not finish at the expected commit. Review this checkout before starting APEX; no rollback or reset was attempted.')
    print('[UPDATED] Local code is now at ' + target + '.')
    try:
        _clean_checkout(git)
    except SyncStopped as exc:
        raise SyncStopped('Code was already updated to the expected commit above. '
                          'The final checkout check needs review; changed .gitignore rules can expose existing local files. '
                          'No rollback, reset, stash or cleanup was attempted. ' + str(exc)) from None
    print('Stop any older APEX process, then run RUN_ERP.bat from the updated application folder inside this Git checkout.')
    print('The helper did not start APEX, install dependencies, run migrations, copy business records or change PostgreSQL.')
    return 0


def main(argv=None, *, source_root: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, help='Existing local Git checkout (or its application subfolder). No remote is selected automatically.')
    parser.add_argument('--check', action='store_true', help='Inspect cached tracking state only; do not fetch or update files.')
    args = parser.parse_args(argv)
    helper_folder = (source_root or Path(__file__).resolve().parents[1]).resolve()
    selected = (args.repo or helper_folder).expanduser().resolve()
    try:
        return _sync(selected, helper_folder, check=args.check)
    except SyncStopped as exc:
        print('[STOP] ' + str(exc))
        return 2
    except KeyboardInterrupt:
        print('\n[STOP] Cancelled. No automatic reset, cleanup or database action was attempted.')
        return 130


if __name__ == '__main__':
    raise SystemExit(main())
