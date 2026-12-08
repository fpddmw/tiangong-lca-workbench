"""Offline computation under an OS sandbox, independent of network permission."""
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid


def available():
    return sys.platform == 'darwin' and Path('/usr/bin/sandbox-exec').is_file()


def execute(root, cwd, argv, *, writable_roots=(), env=None, timeout=60, guard=lambda: None, execution_lease=None,
            private_read_paths=(), reviewer_read_only=False):
    if not available():
        raise ValueError('An offline OS sandbox is unavailable; no unconfined computation was started.')
    if not isinstance(argv, list) or not argv or any(not isinstance(x, str) or '\0' in x for x in argv):
        raise ValueError('Provide the executable and its arguments as a list.')
    if reviewer_read_only and writable_roots:
        raise ValueError('Offline reviewer checks cannot acquire workspace write roots.')
    root, cwd = Path(root).resolve(), Path(cwd).resolve()
    environment = dict(env or {})
    binary = shutil.which(argv[0], path=environment.get('PATH'))
    if binary is None:
        raise ValueError('The selected local executable is unavailable.')
    output = Path(tempfile.mkdtemp(prefix='htam-local-check-')).resolve()
    environment.update(HTAM_CHECK_OUTPUT=str(output), TMPDIR=str(output), PYTHONDONTWRITEBYTECODE='1')

    system = ['/System', '/usr', '/bin', '/sbin', '/opt', '/Library/Frameworks', '/dev', '/private/etc']
    reads = {str(root), str(cwd), str(output), str(Path(binary).resolve().parent),
             str(Path(sys.prefix).resolve()), str(Path(sys.base_prefix).resolve()), *system}
    writes = {str(output), *(str(Path(p).resolve()) for p in writable_roots)}
    private = {str(root / name) for name in ('.secrets', '.state', '.foundry', '.codex', '.claude', '.env', '.control')}
    private.update(str(Path(p).resolve()) for p in private_read_paths)
    home = Path.home()
    private.update(str(home / name) for name in ('.ssh', '.aws', '.dsh', '.codex', '.config', 'Library')
                   if not root.is_relative_to(home / name) and not cwd.is_relative_to(home / name))
    for p in root.glob('.env*'):
        private.add(str(p.resolve()))
    for p in (root / '.control').glob('*.local.json') if (root / '.control').is_dir() else ():
        private.add(str(p.resolve()))

    # Public tracked guardrail/reference files remain readable in offline checks.
    public_control_literals = [
        str((root / rel).resolve())
        for rel in ('.control/policy.json', '.control/flow-guardrails.json')
        if (root / rel).exists()
    ]
    public_control_subpaths = [
        str((root / rel).resolve())
        for rel in ('.control/reference-indexes',)
        if (root / rel).exists()
    ]

    def paths(operation, values):
        return '(' + operation + ' ' + ' '.join('(subpath ' + json.dumps(p) + ')' for p in sorted(values)) + ')'

    policy_lines = [
        '(version 1)', '(deny default)', '(import "system.sb")', '(allow process*)', '(allow sysctl-read)',
        '(allow signal (target self))', '(deny network*)',
        '(allow file-read-metadata)', paths('allow file-read*', reads),
        paths('deny file-read*', private), '(deny file-write*)',
        paths('allow file-write*', writes),
    ]
    if reviewer_read_only:
        from workspace_files import CREDENTIAL_FILES, CREDENTIAL_PARTS, PRIVATE_CONTROL_PARTS

        private_names = (CREDENTIAL_FILES | CREDENTIAL_PARTS | PRIVATE_CONTROL_PARTS | {'.git', '.config', '.dsh'}) - {'.toolchain'}
        names = '|'.join(re.escape(name) for name in sorted(private_names))
        private_pattern = (r'/(' + names + r'|\.env[^/]*|\.codex[^/]*|[^/]*\.(pem|key|p12|pfx))(/|$)')
        exec_literals = sorted({str(Path(binary)), str(Path(binary).resolve())})
        policy_lines.extend([
            '(deny process-fork)',
            '(deny process-exec)',
            '(allow process-exec ' + ' '.join('(literal ' + json.dumps(p) + ')' for p in exec_literals) + ')',
            '(deny file-read* (regex #"' + private_pattern + '"))',
        ])

    # In macOS Seatbelt, later file-read* rules override earlier deny rules for exact public files.
    if public_control_literals:
        policy_lines.append('(allow file-read* ' + ' '.join('(literal ' + json.dumps(p) + ')' for p in sorted(public_control_literals)) + ')')
    if public_control_subpaths:
        policy_lines.append(paths('allow file-read*', public_control_subpaths))

    policy = '\n'.join(policy_lines)
    guard()
    key = 'local-check:' + uuid.uuid4().hex
    if execution_lease:
        execution_lease.tool_intent(key)
    try:
        process = subprocess.Popen(['/usr/bin/sandbox-exec', '-p', policy, binary, *argv[1:]], cwd=cwd,
                                   env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, start_new_session=True)
    except OSError:
        if execution_lease:
            execution_lease.tool_not_started(key)
        raise
    if execution_lease:
        execution_lease.tool_spawned(key, process)
    deadline = time.monotonic() + min(max(timeout, 1), 300)
    try:
        while True:
            guard()
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(argv, timeout)
            try:
                stdout, stderr = process.communicate(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                continue
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
    return {'exit_code': process.returncode, 'stdout': stdout[-30000:], 'stderr': stderr[-10000:],
            'output_directory': str(output), 'network': 'denied', 'writable_roots': sorted(writes)}
