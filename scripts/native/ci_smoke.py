"""CI-only disposable clean-install smoke. No model inference or host services.

Hosted runners have less than the workstation's 75 GiB reserve. The explicit
fixture-only override below is restricted to RUNNER_TEMP and never affects the
normal installer/model-pack reserve. This script cannot run on a user's laptop.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import urllib.request
import zipfile

from bootstrap import install, platform_id, safe_extract

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--platform', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if os.environ.get('GITHUB_ACTIONS') != 'true' or not os.environ.get('RUNNER_TEMP'):
        raise RuntimeError('This disposable smoke command is for GitHub Actions only')
    temporary = Path(os.environ['RUNNER_TEMP']).resolve()
    output = args.output.resolve()
    if not output.is_relative_to(temporary) or output == temporary:
        raise ValueError('CI package output must stay under the disposable RUNNER_TEMP')
    if args.platform != platform_id():
        raise ValueError('The native runner must match the package architecture')
    spec = importlib.util.spec_from_file_location('native_builder', ROOT/'scripts/release/build_native.py')
    sys.path.insert(0, str(ROOT/'scripts/release'))
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    setup = None
    if args.platform.startswith('windows'):
        setup = builder.compile_windows_setup(ROOT, temporary/'Setup.exe')
    # Test and upload the same small archive that users will download.
    result = builder.build_native(ROOT, output, args.platform, bundle_uv=False,
        windows_setup=setup, reserve_bytes=0)
    extracted = temporary/'native-extracted'
    safe_extract(output, extracted)
    config = json.loads((extracted/'configs/native-platforms.json').read_text(encoding='utf-8'))
    pin = config['uv'][args.platform]
    archive = builder.fetch_uv(pin, temporary)
    uv = temporary/('fixture-uv.exe' if args.platform.startswith('windows') else 'fixture-uv')
    if args.platform.startswith('windows'):
        with zipfile.ZipFile(archive) as reader, uv.open('xb') as writer:
            writer.write(reader.read('uv.exe'))
    else:
        with tarfile.open(archive, 'r:gz') as reader, uv.open('xb') as writer:
            member = pin['name'].removesuffix('.tar.gz')+'/uv'
            with reader.extractfile(member) as input_file:
                writer.write(input_file.read())
        uv.chmod(0o755)
    home = temporary/'native-installed'
    installed = install(extracted, home, uv, accept=True, reserve_bytes=0)
    python = home/'environments/studio'/('Scripts/python.exe' if args.platform.startswith('windows') else 'bin/python')
    control = [str(python), '-B', str(home/'scripts/automation/native_services.py')]
    environment = {**os.environ, 'LOCAL_AI_STUDIO_HOME': str(home), 'PYTHONUTF8': '1', 'PYTHONDONTWRITEBYTECODE': '1'}
    started = False
    try:
        subprocess.run(control+['start', 'dashboard', '--root', str(home)], env=environment, cwd=home, check=True, timeout=90)
        started = True
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        routes = {}
        for route in ('/health', '/', '/model-graph', '/models', '/n8n/dashboard', '/system/resources'):
            with opener.open('http://127.0.0.1:8002'+route, timeout=15) as response:
                payload = response.read()
                if response.status != 200 or not payload:
                    raise AssertionError('Clean native route failed: '+route)
                routes[route] = {'status': response.status, 'bytes': len(payload)}
        if any((home/'models').rglob('*.gguf')):
            raise AssertionError('Clean core installation unexpectedly included model weights')
        report = {'schema': 1, 'platform': args.platform, 'package': result, 'install': installed,
            'routes': routes, 'model_inference': False, 'visual_review': False}
        (output.parent/'native-smoke-report.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf-8')
        print(json.dumps({'clean_install_smoke': 'passed', 'platform': args.platform, 'routes': len(routes)}))
    finally:
        if started:
            subprocess.run(control+['stop', 'dashboard', '--root', str(home)], env=environment, cwd=home, check=True, timeout=30)


if __name__ == '__main__':
    main()
