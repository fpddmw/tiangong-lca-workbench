"""Stateless Responses API host for independent read-only scientific review."""

from contextlib import ExitStack, closing
import http.client
from itertools import islice
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from threading import Event
import time
from urllib.parse import urlsplit

from agent_base import CapabilityUnavailable, StopRequested, identity, native_cli_environment, native_start_boundary
from harness_hosts import EFFORT_LEVELS, NativeStartRejected
import local_check
from safe_diagnostics import safe_text as safe_diagnostic, safe_value
from workspace_files import (
    PRIVATE_CONTROL_PARTS,
    is_credential_filename,
    is_credential_path,
    is_public_control_path,
    scientific_path,
)

DEFAULT_BASE_URL = 'https://api.openai.com/v1'
INSTRUCTIONS = (
    'You are an independent read-only LCA scientific reviewer for TianGong LCA datasets. '
    'Do NOT waste tool calls reading AGENTS.md, roles/reviewer.md, or general workflow docs; '
    'all review criteria are supplied here and in the user prompt.\n'
    'Evaluate the candidate files and closure facts under TianGong TG-DATA-DEFAULTS v3 (P1–P3):\n'
    '1. Functional unit, declared scope, and quantitative reference (qRef) alignment.\n'
    '2. Physical/elemental conservation (mass, carbon, energy balances, coproducts vs wastes).\n'
    '3. Hard schema & redline compliance (EF 3.1 protection, net-new version 01.01.000, '
    'no emission elementary flows on Inputs, unit/dimension compatibility, no poisoned/banned generic flows).\n'
    '4. P1/P2: Check citation provenance. Expect reproducible engineering baselines where measurements are unavailable: '
    'stoichiometric, elemental, or moisture balance back-calculation, rated power × load factor / throughput, '
    'dry/wet basis conversion, or a justified fixed design point or midpoint (e.g., for 25–40% moisture). '
    'Accept valid estimates when comments or useAdviceForDataSet distinguish source facts, methods, estimates, '
    'applicability limits, and exclusions. Reject invented citations or numbers presented as measured data.\n'
    '5. P3: Keep decisive feedstocks, core utilities, and major emissions quantified in exchanges. '
    'A bounded estimate with its range disclosed is preferable to silently zeroing or deleting a key flow into an unlinked disclaimer.\n'
    'Verdicts: Use pass when the candidate meets these criteria and the hard gates. '
    'Reserve blocked for an irreconcilable admission or regulatory redline on the target itself, such as hazardous and non-hazardous '
    'wastes bound to one locked Flow, or sole evidence from restricted commercial databases or single-indicator GHG-only summaries. '
    'Use needs_revision for missing or unreconciled parameters, a missing Process, or scope that needs narrowing or splitting. '
    'Specify a Minimum Viable Engineering Remedy with the affected field and the calculation, evidence, or split needed.\n'
    'Inspect the candidate files using parallel read_file/local_check calls, then respond ONLY with JSON:\n'
    '{"verdict": "pass" | "needs_revision" | "blocked", "summary": "<concise summary>", '
    '"blocking_findings": [{"code": "<short_code>", "field": "<path_or_section>", "detail": "<actionable fix>"}], '
    '"advisory_notes": [{"detail": "<optional non-blocking suggestion>"}]}'
)
MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_TEXT_BYTES = 64_000
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
MAX_SEARCH_ENTRIES = 2000
MAX_SEARCH_BYTES = 8 * 1024 * 1024
DEFAULT_MIN_MAX_STEPS = 80
DEFAULT_MIN_TIMEOUT_SECONDS = 120
KEY_PATTERN = re.compile(r'\bsk-[A-Za-z0-9_-]+')
API_IDENTIFIER = re.compile(r'[A-Za-z0-9._:-]{1,256}')
PRIVATE_PARTS = PRIVATE_CONTROL_PARTS | {'.git', '.venv', '.config', '.dsh'}


def reject_inline_keys(value):
    """Reject inline API keys in shared/bound profile files."""
    if isinstance(value, dict):
        for name, item in value.items():
            if name.casefold().replace('-', '').replace('_', '') in {'apikey', 'openaikey', 'openaiapikey'}:
                raise CapabilityUnavailable('Responses profiles must reference an external API key.')
            reject_inline_keys(name)
            reject_inline_keys(item)
    elif isinstance(value, list):
        for item in value:
            reject_inline_keys(item)
    elif isinstance(value, str) and KEY_PATTERN.search(value):
        raise CapabilityUnavailable('Responses profiles must reference an external API key.')


def key_file_path(root, host):
    return (Path(root) / Path(host['api_key_file']).expanduser()).resolve() if host.get('api_key_file') else None


def _endpoint(value):
    try:
        if not isinstance(value, str) or any(ord(char) <= 32 for char in value) or '\\' in value:
            raise ValueError
        url = urlsplit(value)
        if (not url.hostname or url.username is not None or url.password is not None or '?' in value or '#' in value
                or url.scheme not in {'http', 'https'}
                or (url.scheme == 'http' and url.hostname not in {'127.0.0.1', 'localhost'})):
            raise ValueError
        url.port
        return url
    except ValueError:
        raise CapabilityUnavailable('Responses base_url must be HTTPS, or HTTP on the local test host.') from None


def _function(name, description, properties, required):
    return {
        'type': 'function',
        'name': name,
        'description': description,
        'strict': False,
        'parameters': {
            'type': 'object',
            'properties': properties,
            'required': required,
            'additionalProperties': False,
        },
    }


def _tools(with_local_check):
    string = {'type': 'string'}
    integer = {'type': 'integer'}
    return [
        _function('read_file', 'Read numbered UTF-8 lines from a workspace file (default lines 1-600, max 1200).',
                  {'path': string, 'start_line': integer, 'end_line': integer}, ['path']),
        _function('list_files', 'List safe immediate children of a workspace directory (default: root).',
                  {'path': string, 'max_entries': integer}, []),
        _function('search_text', 'Find matching lines in a workspace file or directory.',
                  {'path': string, 'pattern': string, 'max_matches': integer}, ['path', 'pattern']),
        *([_function('local_check', 'Run an offline Python script within the macOS read-only sandbox.',
                     {'argv': {'type': 'array', 'items': string}, 'timeout': integer}, ['argv'])]
          if with_local_check else []),
    ]


class _APIError(Exception):
    def __init__(self, category, status=None, *, uncertain=False):
        super().__init__(category)
        self.category, self.status, self.uncertain = category, status, uncertain


def _http_category(status, error):
    error = error if isinstance(error, dict) else {}
    if status in (401, 403):
        return 'authentication_failed'
    codes = {value for field in ('code', 'type') if isinstance(value := error.get(field), str)}
    if codes & {'insufficient_quota', 'billing_hard_limit_reached', 'credit_balance_exhausted', 'quota_exceeded'}:
        return 'quota_exhausted'
    if status == 429 or 'rate_limit_exceeded' in codes:
        return 'rate_limited'
    return 'http_error' if status is not None else 'response_failed'


def _safe_result(value, key):
    if isinstance(value, dict):
        return {name.replace(key, '[REDACTED]'): _safe_result(item, key) for name, item in value.items()}
    if isinstance(value, list):
        return [_safe_result(item, key) for item in value]
    return value.replace(key, '[REDACTED]') if isinstance(value, str) else value


def _integer(value, name, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f'{name} must be an integer from {minimum} to {maximum}.')
    return value


def _search_pattern(pattern):
    if not isinstance(pattern, str) or not pattern or len(pattern) > 200:
        raise ValueError('Provide a non-empty search pattern of up to 200 characters.')
    syntax = re.sub(r'\\[^0-9]|\[(?:\\.|[^\\\]])*\]', '', pattern)
    if re.search(r'[()]|\\[0-9]', syntax) or len(re.findall(r'[*+?{]', syntax)) > 1:
        raise ValueError('Use a simple search pattern without groups or multiple quantifiers.')
    return re.compile(pattern)


class OpenAIResponsesAdapter:
    requires_program_work_root = False
    tool_boundary = 'OpenAI Responses API read-only file tools + macOS sandbox-exec offline local_check'
    resume_operation = 'unavailable_stateless_api'
    read_operation = 'retained_native_api_receipt_only'
    stop_operation = 'in_process_cancellation_only'

    @staticmethod
    def configure(root, config):
        if config.get('role') != 'scientific_reviewer' or config.get('profile') != 'read-only-evidence':
            raise CapabilityUnavailable('Responses API requires the read-only scientific reviewer role.')
        host = config.get('host')
        if not isinstance(host, dict) or host.get('adapter') != 'openai-responses':
            raise CapabilityUnavailable('Expected the openai-responses host adapter.')
        reject_inline_keys(config)
        _endpoint(host.get('base_url', DEFAULT_BASE_URL))
        if ('api_key_file' in host and (not isinstance(host['api_key_file'], str)
                or not host['api_key_file'].strip() or '\x00' in host['api_key_file'])):
            raise CapabilityUnavailable('Responses api_key_file must name a non-empty path.')
        if ('api_key_env' in host and (not isinstance(host['api_key_env'], str)
                or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', host['api_key_env']))):
            raise CapabilityUnavailable('Responses api_key_env must name an environment variable.')
        if not (host.get('api_key_file') or host.get('api_key_env')):
            raise CapabilityUnavailable('Configure an external Responses api_key_file or api_key_env.')
        policy = config.get('native_policy', {'sandbox': 'read-only', 'network_access': False, 'writable_roots': []})
        if (not isinstance(policy, dict) or policy.get('sandbox') != 'read-only'
                or policy.get('network_access') is not False or policy.get('writable_roots') != []):
            raise CapabilityUnavailable('Responses reviewer requires a read-only policy with no network or writable roots.')
        config['native_policy'] = policy
        if config.get('effort') is not None and config['effort'] not in EFFORT_LEVELS:
            raise CapabilityUnavailable('Unsupported Responses reasoning effort.')
        try:
            _integer(host.get('max_steps', DEFAULT_MIN_MAX_STEPS), 'max_steps', 1, 200)
            _integer(host.get('timeout_seconds', DEFAULT_MIN_TIMEOUT_SECONDS), 'timeout_seconds', 1, 600)
        except ValueError as exc:
            raise CapabilityUnavailable(str(exc)) from None

    @staticmethod
    def tool_capabilities(config):
        return {'read_files', 'local_checks'} if local_check.available() else {'read_files'}

    @staticmethod
    def scope_writes(root, config, *, original=None, work=None, receipt=None):
        return config

    def __init__(self, root, config):
        self.configure(root, config)
        self.root = Path(root).resolve(strict=True)
        self.config = config
        self.host = config['host']
        self.endpoint = _endpoint(self.host.get('base_url', DEFAULT_BASE_URL))
        self.key_file = key_file_path(self.root, self.host)
        self.native_identity = None
        self.cancelled = Event()

    def _effective_max_steps(self) -> int:
        raw = int(self.host.get('max_steps', DEFAULT_MIN_MAX_STEPS))
        if self.host.get('strict_max_steps'):
            return raw
        return max(raw, DEFAULT_MIN_MAX_STEPS)

    def _effective_timeout_seconds(self) -> int:
        raw = int(self.host.get('timeout_seconds', DEFAULT_MIN_TIMEOUT_SECONDS))
        if self.host.get('strict_timeout_seconds'):
            return raw
        return max(raw, DEFAULT_MIN_TIMEOUT_SECONDS)

    def _api_key(self):
        try:
            if self.key_file is None:
                value = os.environ.get(self.host['api_key_env'], '')
            else:
                fd = os.open(self.key_file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd, 'rb') as key_stream:
                    info = os.fstat(fd)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        raise ValueError
                    raw = key_stream.read(65537)
                if len(raw) > 65536:
                    raise ValueError
                value = raw.decode('utf-8').strip()
                if value.startswith('{'):
                    value = json.loads(value).get('OPENAI_API_KEY')
            if isinstance(value, str) and re.fullmatch(r'[!-~]+', value.strip()):
                return value.strip()
        except (OSError, ValueError, AttributeError):
            pass
        raise NativeStartRejected('api_key_unavailable')

    @staticmethod
    def _private(rel):
        if is_credential_path(rel):
            return True
        if is_public_control_path(rel):
            return False
        if rel.parts == ('.control',):
            return False
        return any(
            part.casefold() in PRIVATE_PARTS
            or part.casefold().startswith(('.env', '.codex'))
            or is_credential_filename(part)
            for part in rel.parts
        )

    def _path(self, value):
        if not isinstance(value, str) or not value or '\x00' in value:
            raise ValueError('Specify a workspace path.')
        lexical = (self.root / value)
        rel_lex = Path(os.path.normpath(lexical)).relative_to(self.root) if Path(os.path.normpath(lexical)).is_relative_to(self.root) else None
        if rel_lex is None or self._private(rel_lex):
            raise ValueError('Path is outside the permitted review evidence.')
        resolved = scientific_path(self.root, value, must_exist=False)
        if self._private(resolved.relative_to(self.root)) or resolved == self.key_file:
            raise ValueError('Path is outside the permitted review evidence.')
        return resolved

    def _text(self, path, max_bytes=MAX_FILE_BYTES):
        rel = path.relative_to(self.root)
        if not rel.parts:
            raise ValueError('Select a regular UTF-8 workspace file.')
        with ExitStack() as stack:
            def open_at(name, flags, directory=None):
                fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                stack.callback(os.close, fd)
                return fd

            fd = open_at(self.root, os.O_DIRECTORY)
            for part in rel.parts[:-1]:
                fd = open_at(part, os.O_DIRECTORY, fd)
            fd = open_at(rel.name, os.O_RDONLY, fd)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > max_bytes or info.st_nlink != 1:
                raise ValueError('Select a bounded, regular UTF-8 workspace file with no hard links.')
            with os.fdopen(fd, 'rb', closefd=False) as stream:
                raw = stream.read(max_bytes + 1)
        if len(raw) > max_bytes or b'\x00' in raw:
            raise ValueError('File exceeds the read limit or contains binary data.')
        return raw.decode('utf-8'), len(raw)

    def read_file(self, path, start_line=1, end_line=600):
        start_line = _integer(start_line, 'start_line', 1, MAX_FILE_BYTES)
        end_line = _integer(end_line, 'end_line', start_line, MAX_FILE_BYTES)
        text, _ = self._text(self._path(path))
        lines = text.splitlines()
        window = min(end_line, start_line + 1199)
        numbered = '\n'.join(f'{index}: {line}' for index, line in enumerate(lines[start_line - 1:window], start_line))
        header = f'Total lines: {len(lines)}\n'
        limit = MAX_TEXT_BYTES - len(header) - len('\n[truncated]')
        body = numbered.encode('utf-8')
        if len(body) > limit or end_line >= start_line + 1200:
            return header + body[:limit].decode('utf-8', errors='ignore') + '\n[truncated]'
        return header + numbered

    def _children(self, directory):
        with os.scandir(directory) as entries:
            for entry in entries:
                child = None
                if not entry.is_symlink():
                    try:
                        candidate = self._path(entry.path)
                        if entry.is_dir(follow_symlinks=False) or (
                                entry.is_file(follow_symlinks=False) and entry.stat(follow_symlinks=False).st_nlink == 1):
                            child = candidate
                    except (ValueError, OSError):
                        pass
                yield child

    def list_files(self, path='.', max_entries=100):
        max_entries = _integer(max_entries, 'max_entries', 1, 500)
        directory = self._path(path)
        names = sorted(str(child.relative_to(self.root)) for child in
                       islice(self._children(directory), MAX_SEARCH_ENTRIES) if child is not None)
        return names[:max_entries]

    def search_text(self, path, pattern, max_matches=40):
        max_matches = _integer(max_matches, 'max_matches', 1, 100)
        regex = _search_pattern(pattern)
        start = self._path(path)
        matches, pending, scanned, remaining = [], [start], 0, MAX_SEARCH_BYTES
        deadline = time.monotonic() + 2
        while pending and scanned < MAX_SEARCH_ENTRIES and remaining > 0 and time.monotonic() < deadline:
            child = pending.pop()
            scanned += 1
            if child is None:
                continue
            try:
                if child.is_dir():
                    pending.extend(islice(self._children(child), MAX_SEARCH_ENTRIES - scanned - len(pending)))
                    continue
                text, size = self._text(child, min(MAX_FILE_BYTES, remaining))
            except (ValueError, OSError):
                continue
            remaining -= size
            for number, line in enumerate(text.splitlines(), 1):
                if time.monotonic() >= deadline:
                    return matches
                if regex.search(line[:1024]):
                    matches.append({'path': str(child.relative_to(self.root)), 'line': number, 'text': line[:240]})
                    if len(matches) == max_matches:
                        return matches
        return matches

    def _local_check(self, argv, timeout=60, *, guard):
        timeout = _integer(timeout, 'timeout', 1, 300)
        if not isinstance(argv, list) or not argv or len(argv) > 64 or any(
                not isinstance(arg, str) or '\x00' in arg or len(arg) > 8000 for arg in argv):
            raise ValueError('Provide a bounded Python argv list.')
        python = Path(sys.executable).resolve()
        if argv[0] not in ('python', 'python3') and (self.root / argv[0]).resolve() != python:
            raise ValueError('The reviewer local check only admits the current Python interpreter.')
        inherited = native_cli_environment(self.root, self.config)
        env = {name: inherited[name] for name in ('LANG', 'LC_ALL')
               if name in inherited and name != self.host.get('api_key_env')}
        return local_check.execute(
            self.root, self.root, [sys.executable, '-B', '-E', '-s', *argv[1:]], writable_roots=(), env=env,
            timeout=timeout, guard=guard, execution_lease=self.config.get('_execution_lease'),
            private_read_paths=(self.key_file,) if self.key_file else (), reviewer_read_only=True,
        )

    def _post_once(self, payload, key):
        endpoint = self.endpoint
        connection = http.client.HTTPSConnection if endpoint.scheme == 'https' else http.client.HTTPConnection
        hostname = '127.0.0.1' if endpoint.scheme == 'http' and endpoint.hostname == 'localhost' else endpoint.hostname
        body = json.dumps(payload)
        if len(body) > MAX_RESPONSE_BYTES:
            raise _APIError('request_size_exceeded')
        try:
            with closing(connection(hostname, endpoint.port, timeout=self._effective_timeout_seconds())) as client:
                client.request('POST', endpoint.path.rstrip('/') + '/responses', body, {
                    'Content-Type': 'application/json',
                    'Authorization': 'Bearer ' + key,
                    'User-Agent': 'tiangong-lca-workbench/2.0',
                })
                with client.getresponse() as response:
                    if response.status != 200:
                        try:
                            err_body = json.loads(response.read(65536))
                        except (ValueError, OSError, RecursionError, http.client.HTTPException):
                            err_body = {}
                        category = _http_category(response.status, err_body.get('error') if isinstance(err_body, dict) else None)
                        raise _APIError(category, response.status, uncertain=response.status >= 500)
                    raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) <= MAX_RESPONSE_BYTES and isinstance(value := json.loads(raw), dict):
                return value
        except (OSError, http.client.HTTPException):
            raise _APIError('transport_error', uncertain=True) from None
        except (ValueError, RecursionError):
            pass
        raise _APIError('invalid_response', uncertain=True)

    def _post(self, payload, key):
        retry_delays = (1.0, 2.5) if self.host.get('retry_transient', True) else ()
        for attempt in range(len(retry_delays) + 1):
            try:
                return self._post_once(payload, key)
            except _APIError as exc:
                transient = exc.category == 'rate_limited' or exc.status in (502, 503, 504) or exc.category == 'transport_error'
                if transient and attempt < len(retry_delays) and not self.cancelled.is_set():
                    time.sleep(retry_delays[attempt])
                    continue
                raise

    @staticmethod
    def _meter(usage, totals):
        if not isinstance(usage, dict):
            return
        fields = {name: usage.get(name) for name in ('input_tokens', 'output_tokens', 'total_tokens')}
        for target, section, field in (
            ('cached_input_tokens', 'input_tokens_details', 'cached_tokens'),
            ('reasoning_output_tokens', 'output_tokens_details', 'reasoning_tokens'),
        ):
            details = usage.get(section)
            fields[target] = details.get(field) if isinstance(details, dict) else None
        for name, count in fields.items():
            if type(count) is int and count >= 0:
                totals[name] += count

    @staticmethod
    def _final(response, items):
        if isinstance(response.get('output_text'), str) and response['output_text'].strip():
            return response['output_text']
        messages = [item['content'] for item in items if item.get('type') == 'message'
                    and item.get('role') == 'assistant' and isinstance(item.get('content'), list)]
        return '\n'.join(part['text'] for message in messages for part in message if isinstance(part, dict)
                         and part.get('type') == 'output_text' and isinstance(part.get('text'), str))

    def execute(self, text, observe=lambda *_: None, guard=lambda: None, *, previous=None, boundary=None, requested_session_id=None):
        if previous is not None or requested_session_id is not None:
            raise CapabilityUnavailable('Stateless Responses runs cannot resume a native session.')
        key = self._api_key()
        started = time.monotonic()
        meter = dict.fromkeys(('input_tokens', 'cached_input_tokens', 'output_tokens',
                               'reasoning_output_tokens', 'total_tokens'), 0)
        model = self.config['model']
        observed_model = None
        check_available = local_check.available()
        history = [{'role': 'user', 'content': text}]
        payload = {
            'model': model,
            'store': False,
            'instructions': INSTRUCTIONS,
            'input': history,
            'tools': _tools(check_available),
            'parallel_tool_calls': True,
            'include': ['reasoning.encrypted_content'],
        }
        if self.config.get('effort') not in (None, 'off'):
            payload['reasoning'] = {'effort': self.config['effort']}

        def check():
            guard()
            if self.cancelled.is_set():
                raise StopRequested('Responses reviewer cancellation requested.', self.config.get('task_run_id'))

        handlers = {'read_file': self.read_file, 'list_files': self.list_files, 'search_text': self.search_text}
        if check_available:
            handlers['local_check'] = lambda **args: self._local_check(**args, guard=check)

        def result(status, **details):
            return {
                'native_identity': self.native_identity,
                'native_status': status,
                'source': 'native_api',
                'stop_confirmed': False,
                'observed_model': observed_model,
                **details,
                'metering': {
                    'native_duration_ms': int(1000 * (time.monotonic() - started)),
                    'usage': meter,
                    'input_usage_includes_cache': True,
                    'cost_usd': None,
                },
            }

        max_steps = self._effective_max_steps()
        try:
            with native_start_boundary(check, boundary):
                response = self._post(payload, key)
            response_id = response.get('id')
            if not isinstance(response_id, str) or not API_IDENTIFIER.fullmatch(response_id) or key in response_id:
                raise _APIError('invalid_response_identity', uncertain=True)
            self.native_identity = identity('openai_responses', 'response', response_id, self.root)
            actual = response.get('model')
            if isinstance(actual, str) and API_IDENTIFIER.fullmatch(actual) and key not in actual:
                observed_model = actual
            observe(self.native_identity, 'inProgress', {
                'response_id': response_id,
                'requested_model': model,
                'actual_model': observed_model,
                'provider': self.config.get('provider_id'),
            })
            seen_calls = set()
            for step in range(max_steps):
                self._meter(response.get('usage'), meter)
                check()
                actual = response.get('model')
                if actual != model and (not isinstance(actual, str) or not re.fullmatch(
                        re.escape(model) + r'-\d{4}-\d{2}-\d{2}', actual)):
                    raise _APIError('model_mismatch')
                observed_model = actual
                if response.get('status') not in (None, 'completed') or response.get('error'):
                    raise _APIError(_http_category(None, response.get('error')))
                items = response.get('output', [])
                if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
                    raise _APIError('invalid_response_output')
                calls = [item for item in items if item.get('type') == 'function_call']
                if not calls:
                    final = self._final(response, items)
                    if not final.strip():
                        raise _APIError('empty_review_result')
                    try:
                        structured = json.loads(final)
                    except (ValueError, RecursionError):
                        cleaned = safe_diagnostic(final.replace(key, '[REDACTED]'))
                    else:
                        cleaned = safe_value(_safe_result(structured, key))
                        cleaned = final if cleaned == structured else json.dumps(cleaned, ensure_ascii=False)
                    return result('completed', result=cleaned)
                if len(calls) > 32:
                    raise _APIError('tool_call_limit_exceeded')
                if step + 1 == max_steps:
                    break
                history.extend(items)
                for call in calls:
                    check()
                    call_id = call.get('call_id')
                    if (not isinstance(call_id, str) or not API_IDENTIFIER.fullmatch(call_id)
                            or call_id in seen_calls or key in call_id):
                        raise _APIError('invalid_tool_call_id')
                    seen_calls.add(call_id)
                    try:
                        arguments = json.loads(call.get('arguments', ''))
                        handler = handlers.get(call.get('name'))
                        if handler is None or not isinstance(arguments, dict):
                            raise ValueError('Tool or arguments are unavailable.')
                        output = json.dumps(safe_value(_safe_result(handler(**arguments), key)), ensure_ascii=False)
                    except StopRequested:
                        raise
                    except subprocess.TimeoutExpired:
                        raise _APIError('local_check_timeout') from None
                    except (ValueError, TypeError, OSError, RecursionError, re.error):
                        output = '{"error":"Tool rejected the requested path, arguments, or operation."}'
                    history.append({'type': 'function_call_output', 'call_id': call_id, 'output': output})
                check()
                response = self._post(payload, key)
            return result('failed', native_failure='max_steps_exceeded')
        except _APIError as exc:
            category = safe_diagnostic(exc.category)
            if self.native_identity is not None:
                return result('failed', native_failure=category)
            rejected = NativeStartRejected(category, exit_code=exc.status)
            if exc.uncertain:
                rejected.observation['native_submission'] = 'unknown'
            raise rejected from None
        except StopRequested:
            return result('failed', native_failure='review_cancelled')

    def readresult(self, native, **kwargs):
        raise CapabilityUnavailable('Stateless Responses API results are only available from the retained run receipt.')

    def stop(self, native, **kwargs):
        self.cancelled.set()
        return {'stop_confirmed': False}

    def close(self):
        self.cancelled.set()
