"""Optional n8n connectors; never opens an existing n8n database or credentials.

The project-owned add-on reuses a user-installed n8n runtime. n8n itself is not
vendored or relicensed as part of Studio. External API writes are explicit CLI
commands requiring a supplied API key, and create a new inactive workflow only.
"""
import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(os.environ.get('LOCAL_AI_STUDIO_HOME') or Path(__file__).resolve().parents[2]).resolve()
OWNED_URL = 'http://127.0.0.1:5680'
CONTROL_URL = 'http://127.0.0.1:5682'
LICENSE_URL = 'https://github.com/n8n-io/n8n/blob/master/LICENSE.md'


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 ** 2), b''):
            value.update(block)
    return value.hexdigest()


def configure_runtime(package, node, *, root=ROOT):
    """Record provenance of existing bits; do not execute/download/copy n8n."""
    package = Path(package).resolve(strict=True)
    node = Path(node).resolve(strict=True)
    metadata = json.loads((package / 'package.json').read_text(encoding='utf-8'))
    if metadata.get('name') != 'n8n' or not (package / 'bin/n8n').is_file():
        raise ValueError('Choose an installed n8n package root')
    if node.name.lower() not in ('node', 'node.exe') or not node.is_file():
        raise ValueError('Choose the native Node.js executable (node or node.exe)')
    files = [node, package / 'package.json', package / 'bin/n8n', package / 'LICENSE.md']
    record = {'schema': 1, 'version': metadata['version'], 'node': str(node),
              'package': str(package), 'entry': str(package / 'bin/n8n'),
              'files': [{'path': str(path), 'bytes': path.stat().st_size, 'sha256': digest(path)} for path in files],
              'runtime_reused': True, 'download_bytes': 0, 'n8n_redistributed': False,
              'license': 'Sustainable Use License 1.0; separate commercial/OEM rights may be required',
              'license_url': LICENSE_URL}
    target = Path(root) / 'configs/n8n-runtime.json'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(record, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    return record


def discover_runtime():
    """Locate existing npm-installed bits only; never install or read profiles."""
    node = shutil.which('node')
    launcher = shutil.which('n8n')
    if not node or not launcher:
        raise RuntimeError('Install Node.js and n8n separately, then enroll their existing runtime')
    entry = Path(launcher).resolve()
    candidates = [entry.parent.parent, entry.parent/'node_modules/n8n', entry.parent.parent/'lib/node_modules/n8n']
    if os.environ.get('APPDATA'):
        candidates.append(Path(os.environ['APPDATA'])/'npm/node_modules/n8n')
    for package in candidates:
        try:
            metadata = json.loads((package/'package.json').read_text(encoding='utf-8'))
            if metadata.get('name') == 'n8n' and (package/'bin/n8n').is_file():
                return {'package': str(package.resolve()), 'node': str(Path(node).resolve())}
        except (OSError, ValueError):
            pass
    raise RuntimeError('The installed n8n package could not be located; supply --package and --node explicitly')


def verify_runtime(*, root=ROOT):
    """Reverify the enrolled executables/license before an owned launch."""
    record = json.loads((Path(root)/'configs/n8n-runtime.json').read_text(encoding='utf-8'))
    package, node = Path(record['package']), Path(record['node'])
    expected = [node, package/'package.json', package/'bin/n8n', package/'LICENSE.md']
    if record.get('schema') != 1 or len(record.get('files', [])) != 4 or Path(record['entry']) != expected[2]:
        raise RuntimeError('Invalid n8n runtime enrollment; review and enroll the runtime again')
    for path, item in zip(expected, record['files']):
        if (not path.is_absolute() or Path(item['path']) != path or not path.is_file()
                or path.stat().st_size != item['bytes'] or digest(path) != item['sha256']):
            raise RuntimeError('The enrolled n8n runtime changed; review and enroll it again')
    metadata = json.loads(expected[1].read_text(encoding='utf-8'))
    if metadata.get('name') != 'n8n' or metadata.get('version') != record.get('version'):
        raise RuntimeError('The enrolled n8n package identity changed')
    return record


def validate_base_url(value, *, allow_remote=False):
    if (not isinstance(value, str) or len(value) > 2048 or value != value.strip()
            or '\\' in value or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ValueError('Choose a valid n8n base URL')
    parsed = urllib.parse.urlsplit(value)
    if parsed.username or parsed.password or parsed.query or parsed.fragment or not parsed.hostname:
        raise ValueError('Use a base URL without credentials, query or fragment')
    try:
        loopback = parsed.hostname.lower() == 'localhost' or ipaddress.ip_address(parsed.hostname).is_loopback
    except ValueError:
        loopback = False
    if parsed.scheme not in ('http', 'https') or (not loopback and (not allow_remote or parsed.scheme != 'https')):
        raise ValueError('Use local loopback, or explicitly allow an HTTPS remote n8n instance')
    if any(part in ('.', '..') for part in urllib.parse.unquote(parsed.path).split('/')):
        raise ValueError('Invalid base URL path')
    # Access port now so invalid/unbounded ports are rejected before networking.
    try:
        parsed.port
    except ValueError as exc:
        raise ValueError('Invalid base URL port') from exc
    return value.rstrip('/')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        # API credentials must never follow a redirect to a different origin.
        return None


class ImportOutcomeUnknown(RuntimeError):
    """The create request may have committed; never recommend a blind retry."""


class N8nClient:
    def __init__(self, base_url, api_key=None, *, allow_remote=False):
        self.base = validate_base_url(base_url, allow_remote=allow_remote)
        if api_key is not None and (not isinstance(api_key,str) or len(api_key)>8192 or any(ord(char)<32 for char in api_key)):
            raise ValueError('Use a valid n8n API key')
        self.key = api_key
        self.http = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def request(self, path, *, body=None, authenticated=False, timeout=15):
        if not path.startswith('/') or '..' in path or path.startswith('//'):
            raise ValueError('Invalid n8n endpoint')
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= 60:
            raise ValueError('Choose a bounded n8n request timeout')
        headers = {'Accept': 'application/json'}
        if authenticated:
            if not self.key:
                raise ValueError('Supply an n8n API key explicitly; existing credentials are never read')
            headers['X-N8N-API-KEY'] = self.key
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode('utf-8')
        if data is not None:
            headers['Content-Type'] = 'application/json'
        request = urllib.request.Request(self.base + path, data=data, headers=headers)
        with self.http.open(request, timeout=timeout) as response:
            if int(response.headers.get('Content-Length', '0')) > 1024 ** 2:
                raise ValueError('n8n response exceeded the connector limit')
            raw = response.read(1024 ** 2 + 1)
            if len(raw) > 1024 ** 2:
                raise ValueError('n8n response exceeded the connector limit')
            value = json.loads(raw) if raw else {}
            if not isinstance(value, dict):
                raise ValueError('n8n returned an invalid JSON response')
            return value

    def status(self):
        health = self.request('/healthz')
        authenticated = False
        if self.key:
            # Verify permission without retaining or returning existing workflows.
            self.request('/api/v1/workflows?limit=1', authenticated=True)
            authenticated = True
        return {'base_url': self.base, 'reachable': True, 'health': health.get('status', 'ok'),
                'api_authenticated': authenticated}

    def import_workflow(self, workflow):
        # New-only POST; no ID, credentials, activation, delete, or update route.
        clean = {key: workflow[key] for key in ('name', 'nodes', 'connections', 'settings')}
        if any(node.get('credentials') for node in clean['nodes']):
            raise ValueError('Exported Studio templates must not contain credentials')
        # Check a missing key before a request so it remains an ordinary input
        # error. After POST, a lost or invalid reply can hide a committed create.
        if not self.key:
            raise ValueError('Supply an n8n API key explicitly; existing credentials are never read')
        try:
            response = self.request('/api/v1/workflows', body=clean, authenticated=True)
        except urllib.error.HTTPError as error:
            if error.code < 500:
                raise
            raise ImportOutcomeUnknown('The n8n create outcome could not be verified') from None
        except (OSError, ValueError):
            raise ImportOutcomeUnknown('The n8n create outcome could not be verified') from None
        identifier = response.get('id')
        if (not isinstance(identifier, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}', identifier)
                or type(response.get('active')) is not bool or not isinstance(response.get('name'), str)):
            raise ImportOutcomeUnknown('The n8n create response could not be verified')
        return {'id': identifier, 'name': response['name'], 'active': response['active']}


def workflow(*, studio_url='http://127.0.0.1:8002', kind='text', payload=None):
    studio_url = validate_base_url(studio_url)
    if not isinstance(kind, str) or not kind or len(kind) > 60 or (payload is not None and not isinstance(payload, dict)):
        raise ValueError('Choose a task kind and JSON input object')
    def node(identifier, name, type_name, version, position, parameters):
        return {'id': identifier, 'name': name, 'type': 'n8n-nodes-base.' + type_name,
                'typeVersion': version, 'position': position, 'parameters': parameters}
    def equal(expression, value, identifier):
        return {'conditions': {'options': {'caseSensitive': True, 'leftValue': '', 'typeValidation': 'strict', 'version': 2},
                'conditions': [{'id': identifier, 'leftValue': expression, 'rightValue': value,
                                'operator': {'type': 'string', 'operation': 'equals'}}], 'combinator': 'and'}}
    settings = [{'id': 'studio_url', 'name': 'studio_url', 'type': 'string', 'value': studio_url},
                {'id': 'kind', 'name': 'kind', 'type': 'string', 'value': kind},
                {'id': 'input', 'name': 'input', 'type': 'object', 'value': json.dumps(payload or {}, ensure_ascii=False)}]
    endpoint = "$('Studio settings').first().json.studio_url"
    job_id = "$('Queue Studio task').first().json.id"
    nodes = [node('start', 'Run manually', 'manualTrigger', 1, [0, 0], {}),
        node('settings', 'Studio settings', 'set', 3.4, [220, 0], {'assignments': {'assignments': settings}, 'options': {}}),
        node('submit', 'Queue Studio task', 'httpRequest', 4.2, [440, 0], {'method': 'POST', 'url': '={{ ' + endpoint + " + '/jobs' }}",
             'sendBody': True, 'specifyBody': 'json', 'jsonBody': '={{ { kind: $json.kind, input: $json.input } }}', 'options': {'timeout': 15000}}),
        node('wait', 'Wait briefly', 'wait', 1.1, [660, 0], {'amount': 2, 'unit': 'seconds'}),
        node('poll', 'Read Studio status', 'httpRequest', 4.2, [880, 0], {'url': '={{ ' + endpoint + " + '/jobs/' + " + job_id + ' }}', 'options': {'timeout': 15000}}),
        node('done', 'Completed?', 'if', 2.2, [1100, 0], equal('={{ $json.status }}', 'completed', 'completed')),
        node('terminal', 'Stopped or failed?', 'if', 2.2, [1320, 160], equal("={{ ['failed','cancelled','interrupted'].includes($json.status) ? 'yes' : 'no' }}", 'yes', 'terminal')),
        node('error', 'Report task failure', 'stopAndError', 1, [1540, 160], {'errorMessage': "={{ 'Studio task ' + $json.id + ': ' + $json.status + ' - ' + ($json.error || 'Read its queue log') }}"}),
        node('result', 'Read Studio result', 'httpRequest', 4.2, [1320, -140], {'url': '={{ ' + endpoint + " + '/jobs/' + " + job_id + " + '/result' }}", 'options': {'timeout': 15000}}),
        node('notes', 'Connection and license notes', 'stickyNote', 1, [180, -380], {'content':
            'User-owned n8n connector, not an embedded/redistributed n8n editor. Set kind/input using GET /models or /model-catalog. '
            'model_id and supported tuning belong in input. Blank input is intentional. Native n8n on this computer can use Studio loopback. '
            'Remote/Cloud/Docker loopback points to a different computer/container: no public tunnel/listener is created. '
            'Stopping this workflow does not cancel an accepted Studio task; explicitly POST /jobs/{id}/cancel with {}. '
            'Review outputs before publishing. This template is inactive and contains no credentials.', 'height': 260, 'width': 960})]
    edge = lambda name: {'node': name, 'type': 'main', 'index': 0}
    connections = {'Run manually': {'main': [[edge('Studio settings')]]},
        'Studio settings': {'main': [[edge('Queue Studio task')]]}, 'Queue Studio task': {'main': [[edge('Wait briefly')]]},
        'Wait briefly': {'main': [[edge('Read Studio status')]]}, 'Read Studio status': {'main': [[edge('Completed?')]]},
        'Completed?': {'main': [[edge('Read Studio result')], [edge('Stopped or failed?')]]},
        'Stopped or failed?': {'main': [[edge('Report task failure')], [edge('Wait briefly')]]}}
    return {'name': 'Local AI Studio - pluggable queued task', 'active': False, 'nodes': nodes,
            'connections': connections, 'settings': {'executionOrder': 'v1', 'executionTimeout': 3900}, 'pinData': {}, 'tags': []}


def capabilities(*, root=ROOT):
    manifest = Path(root) / 'configs/n8n-runtime.json'
    installed = False
    version = None
    try:
        record = json.loads(manifest.read_text(encoding='utf-8'))
        installed = Path(record['entry']).is_file() and Path(record['node']).is_file()
        version = record['version']
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {'external': {'supported': True, 'default_url': 'http://127.0.0.1:5678',
                        'connection': 'Native same-PC loopback; explicit API-key import or manual template import',
                        'remote_cloud': 'Requires separately approved authenticated networking; never automatic'},
            'owned': {'supported': installed, 'runtime_version': version, 'base_url': OWNED_URL,
                      'user_folder': str(Path(root) / 'state/n8n-owned'), 'port': 5680, 'broker_port': 5681, 'control_port': 5682,
                      'start_script': 'scripts/automation/native_services.py start n8n-owned', 'stop_script': 'scripts/automation/native_services.py stop n8n-owned',
                      'runtime_bundled': False},
            'template': 'workflows/n8n/local-ai-pluggable-task.json', 'license_url': LICENSE_URL,
            'license_note': 'Optional user-installed n8n add-on for personal/internal use. Commercial redistribution or editor embedding needs separate rights.'}


def safe_error(error):
    """Actionable public errors without URLs, response bodies, paths or secrets.

    External servers and local subprocess diagnostics are not trusted UI copy.
    Callers can log their own operation name, but must not echo these exceptions.
    """
    if isinstance(error, ImportOutcomeUnknown):
        return {'code': 'import_unknown', 'message': 'The workflow import outcome could not be verified. n8n may already have created it; check the selected editor before importing again.'}
    if isinstance(error, urllib.error.HTTPError):
        if error.code in (401, 403):
            return {'code': 'authentication', 'message': 'n8n rejected the API key or its permissions. Create a key in n8n settings and try again.'}
        if 300 <= error.code < 400:
            return {'code': 'redirect', 'message': 'n8n redirected the request. Use its final base URL directly; API keys are never forwarded through redirects.'}
        if error.code == 404:
            return {'code': 'endpoint', 'message': 'The n8n endpoint was not found. Check the base URL and whether its public API is available.'}
        if error.code == 429:
            return {'code': 'rate_limit', 'message': 'n8n is limiting requests. Wait briefly and try again.'}
        if error.code in (400, 405, 422):
            return {'code': 'request_rejected', 'message': 'n8n could not accept this request. Check the connection and workflow settings.'}
        return {'code': 'service', 'message': 'n8n could not complete the request. Check its status and try again.'}
    if isinstance(error, (TimeoutError, socket.timeout, subprocess.TimeoutExpired)):
        return {'code': 'timeout', 'message': 'n8n did not respond in time. It may still be starting; refresh its status before trying again.'}
    if isinstance(error, urllib.error.URLError):
        if isinstance(error.reason, (TimeoutError, socket.timeout)):
            return {'code': 'timeout', 'message': 'n8n did not respond in time. It may still be starting; refresh its status before trying again.'}
        return {'code': 'unreachable', 'message': 'Could not reach n8n. Start the selected instance and check its base URL.'}
    if isinstance(error, (json.JSONDecodeError, UnicodeDecodeError)):
        return {'code': 'response', 'message': 'n8n returned an unreadable response. Check that the URL points to an n8n instance.'}
    if isinstance(error, ValueError):
        return {'code': 'invalid_request', 'message': 'Check the n8n base URL, API key and task input. Use a JSON object and a local URL, or explicitly allow an HTTPS remote connection.'}
    if isinstance(error, RuntimeError):
        return {'code': 'action_blocked', 'message': 'The local n8n action could not complete safely. Refresh its status and check the project n8n logs; active workflows must finish before stopping.'}
    if isinstance(error, OSError):
        return {'code': 'unavailable', 'message': 'The n8n connection is unavailable. Refresh its status and check the selected instance.'}
    return {'code': 'unexpected', 'message': 'The n8n action could not complete. Refresh its status before trying again.'}


def connection_status(base_url,api_key=None,*,allow_remote=False):
    """Explicit user check; distinguish health from optional API permission."""
    client=N8nClient(base_url,api_key,allow_remote=allow_remote)
    value={'base_url':client.base,'reachable':False,'api_authenticated':False,'state':'unreachable'}
    try:
        client.request('/healthz',timeout=5)
        value.update(reachable=True,state='reachable',message='n8n is reachable. Download a workflow to import manually, or supply an API key for the import shortcut.')
    except Exception as error:
        return {**value,**safe_error(error)}
    if api_key:
        try:
            client.request('/api/v1/workflows?limit=1',authenticated=True,timeout=5)
            value.update(api_authenticated=True,state='verified',message='n8n is reachable and the API key can list workflows. Creating a workflow also requires create permission.')
        except Exception as error:
            value.update(state='key_error',**safe_error(error))
    return value


def studio_workflow(kind,payload,source):
    """Explicit UI handoff; never drop attachments or execute a Studio job."""
    from queue_contracts import FIELDS,REQUIRED,validate
    if source=='blank':
        if kind!='text' or payload!={}:raise ValueError('The blank starter uses an empty text task')
        return workflow()
    if source!='current' or kind not in FIELDS or kind=='service' or not isinstance(payload,dict):
        raise ValueError('Choose a blank starter or the current Studio task')
    files={name for name,spec in FIELDS[kind].items() if spec[0]=='file'}
    if any(payload.get(name) for name in files) or any(name in files for name in REQUIRED[kind]):
        raise ValueError('This workflow needs file inputs. Use a blank starter and configure persistent file inputs in n8n; browser uploads cannot be embedded.')
    validate(kind,payload)
    return workflow(kind=kind,payload=payload)


def dashboard_state(*, root=ROOT):
    """Sanitized, read-only dashboard contract; never contacts external n8n.

    Only the enrolled project runtime and its owned control profile are read.
    The two local health requests have one-second bounds. No credentials,
    process IDs, installation paths or raw diagnostics leave this function.
    """
    available = capabilities(root=root)
    supported = available['owned']['supported'] is True
    observed = owned_status(root=root, health_timeout=1, control_timeout=1) if supported else {}
    running = observed.get('running') is True
    ready = observed.get('ready') is True
    control_ready = observed.get('control_ready') is True
    count = observed.get('active_executions')
    active = count if type(count) is int and 0 <= count <= 1_000_000 else None
    version = available['owned'].get('runtime_version')
    if not isinstance(version, str) or not re.fullmatch(r'[0-9][0-9A-Za-z.+_-]{0,59}', version):
        version = None
    if not supported:
        state, label = 'unconfigured', 'Not configured'
        message = 'A separately installed n8n runtime must be enrolled before using this local instance. You can still connect your own instance or download a workflow.'
    elif observed.get('error'):
        state, label = 'error', 'Needs attention'
        message = 'The local instance could not be verified. Refresh its status and check the project n8n logs before starting or stopping it.'
    elif not running:
        state, label = 'stopped', 'Stopped'
        message = 'Start the separate local instance when you want to build or run automations.'
    elif ready and control_ready:
        state, label = 'ready', 'Ready'
        message = ('Open the editor to build an automation. Imported Studio workflows remain inactive until you review them.' if active in (None, 0)
                   else 'Automations are running. Let them finish before stopping this local instance.')
    else:
        state, label = 'starting', 'Starting'
        message = 'The recorded local process is running but is not ready yet. First startup can take a little longer; refresh shortly.'
    owned = {'state': state, 'label': label, 'message': message, 'supported': supported,
             'runtime_version': version, 'base_url': OWNED_URL, 'running': running,
             'ready': ready, 'control_ready': control_ready, 'active_executions': active,
             'can_start': supported and state == 'stopped',
             'can_stop': running and ready and control_ready and active == 0,
             'can_open': running and ready}
    return {'schema': 1, 'owned': owned,
            'external': {'supported': True, 'default_url': 'http://127.0.0.1:5678',
                         'state': 'not_checked', 'message': 'Connect an instance you manage. Studio checks it only when you ask and never reads its local profile or credentials.'},
            'studio': {'base_url': 'http://127.0.0.1:8002'},
            'template': {'download_url': '/n8n/template', 'name': 'Local AI Studio - pluggable queued task'},
            'license': {'url': LICENSE_URL, 'note': available['license_note'], 'runtime_bundled': False}}


def owned_action(action):
    if action not in ('start', 'stop'):
        raise ValueError('Choose start or stop')
    from platform_runtime import run_control
    result = run_control(f'{action}-n8n-owned.ps1', root=ROOT)
    if result.returncode:
        raise RuntimeError('Owned n8n action failed; inspect its project logs. ' + result.stderr[-1600:])
    return {'action': action, 'message': result.stdout.strip(), 'base_url': OWNED_URL}


def owned_status(*, root=ROOT, health_timeout=3, control_timeout=3):
    """Only the recorded project instance; never inspect the external profile."""
    import psutil
    from datetime import datetime
    value = {'running': False, 'ready': False, 'control_ready': False, 'base_url': OWNED_URL}
    try:
        record = json.loads((Path(root) / 'logs/n8n-owned-process.json').read_text(encoding='utf-8'))
        process = psutil.Process(record['pid'])
        if Path(process.exe()).resolve() != Path(record['executable']).resolve() or abs(process.create_time() - datetime.fromisoformat(record['started'].replace('Z', '+00:00')).timestamp()) > .1:
            return {**value, 'error': 'Owned n8n process identity changed'}
        value['running'] = True
        try:
            N8nClient(OWNED_URL).request('/healthz', timeout=health_timeout)
            value['ready'] = True
        except (OSError, ValueError):
            value['starting'] = True
            return value
        control = json.loads((Path(root) / 'state/n8n-owned/control.json').read_text(encoding='utf-8'))
        if control['pid'] != record['pid'] or control['port'] != 5682:
            return {**value, 'error': 'Owned n8n control identity changed'}
        request = urllib.request.Request(CONTROL_URL + '/status', data=b'{}', headers={
            'Content-Type': 'application/json', 'Authorization': 'Bearer ' + control['token']})
        http = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        with http.open(request, timeout=control_timeout) as response:
            raw = response.read(16385)
            if len(raw) > 16384:
                return {**value, 'error': 'Owned n8n control response exceeded its limit'}
            status = json.loads(raw)
        if not isinstance(status, dict):
            return {**value, 'error': 'Owned n8n control returned an invalid response'}
        if status.get('pid') != record['pid']:
            return {**value, 'error': 'Owned n8n control PID changed'}
        value.update(control_ready=True, active_executions=status.get('active_executions'), runtime_version=status.get('runtime_version'))
        return value
    except (FileNotFoundError, psutil.NoSuchProcess):
        return value
    except (OSError, ValueError, KeyError, TypeError, psutil.AccessDenied):
        return {**value, 'error': 'Owned n8n status could not be verified'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    sub.add_parser('capabilities')
    configure = sub.add_parser('configure-runtime'); configure.add_argument('--package'); configure.add_argument('--node'); configure.add_argument('--auto', action='store_true', help='Enroll an existing Node.js/n8n installation found on PATH')
    export = sub.add_parser('export'); export.add_argument('--output', required=True); export.add_argument('--kind', default='text'); export.add_argument('--input-json', default='{}')
    for operation in ('status', 'import-template'):
        command = sub.add_parser(operation); command.add_argument('--url', default='http://127.0.0.1:5678'); command.add_argument('--allow-remote', action='store_true'); command.add_argument('--key-env', default='C_AI_N8N_API_KEY')
    sub.add_parser('start-owned'); sub.add_parser('stop-owned'); sub.add_parser('status-owned')
    args = parser.parse_args()
    if args.action == 'capabilities':
        value = capabilities()
    elif args.action == 'configure-runtime':
        if args.auto:
            if args.package or args.node:parser.error('Use --auto or explicit --package and --node')
            discovered=discover_runtime();value=configure_runtime(discovered['package'],discovered['node'])
        else:
            if not args.package or not args.node:parser.error('Supply --package and --node, or use --auto')
            value = configure_runtime(args.package, args.node)
    elif args.action == 'export':
        value = workflow(kind=args.kind, payload=json.loads(args.input_json))
        with Path(args.output).open('x', encoding='utf-8') as output:
            output.write(json.dumps(value, indent=2, ensure_ascii=False) + '\n')
        value = {'exported': str(Path(args.output).resolve()), 'active': False}
    elif args.action in ('start-owned', 'stop-owned'):
        value = owned_action(args.action.split('-')[0])
    elif args.action == 'status-owned':
        value = owned_status()
    else:
        client = N8nClient(args.url, os.environ.get(args.key_env), allow_remote=args.allow_remote)
        value = client.status() if args.action == 'status' else client.import_workflow(workflow())
    print(json.dumps(value, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
