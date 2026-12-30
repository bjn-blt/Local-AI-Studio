"""Run reviewed software fixtures; never launch model benchmarks or live services.

Fixtures use canonical temporary databases/files under cache/testing and mock
external engines, without installed model weights or private workstation state. This is a regression
runner, not a clean-host installation, browser or model-quality certification.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT/'scripts/benchmark'
PYTHON_SUITES = (
    'test_file_workflow.py', 'test_import_safety.py', 'test_input_adapters.py', 'test_memory_recovery.py',
    'test_model_canvas.py', 'test_model_explorer_routes.py', 'test_model_graph.py', 'test_model_import_integrity.py',
    'test_model_registry.py', 'test_n8n_dashboard.py', 'test_n8n_integration.py',
    'test_native_platform.py', 'test_native_services.py', 'test_native_model_adapters.py', 'test_native_installation.py',
    'test_netron_viewer.py', 'test_optional_storage.py', 'test_platform_adapters.py',
    'test_platform_contracts.py', 'test_queue_calendar.py', 'test_queue_resources.py',
    'test_research_models.py', 'test_retry_jobs.py', 'test_runtime_context.py',
    'test_storage_defaults.py', 'test_task_estimates.py', 'test_telemetry_storage.py', 'test_ui_encoding.py',
)
NODE_SUITES = (
    'test-dashboard-data.cjs', 'test-dashboard-form-flow.cjs',
    'test-dashboard-playback.cjs', 'test-model-explorer.cjs', 'test-model-graph.cjs',
    'test-model-import.cjs', 'test-model-panel.cjs', 'test-model-structure-canvas.cjs',
    'test-n8n-owned.cjs', 'test-n8n-panel.cjs', 'test-n8n-workflows.cjs', 'test-netron-parser.cjs', 'test-native-setup.cjs',
    'test-platform-groups.cjs', 'test-queue-calendar.cjs', 'test-ui-text.cjs',
)
RELEASE_SUITES = ('test_release_package.py',)


def suites(group):
    result = []
    if group in ('all', 'backend'):
        result.extend(('python', name) for name in PYTHON_SUITES)
    if group in ('all', 'ui'):
        result.extend(('node', name) for name in NODE_SUITES)
    if group in ('all', 'release'):
        result.extend(('python', name) for name in RELEASE_SUITES)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--group', choices=('all', 'backend', 'ui', 'release'), default='all')
    parser.add_argument('--list', action='store_true', help='List fixtures without importing or running them')
    parser.add_argument('--node', help='Explicit Node.js executable, otherwise use Node.js on PATH')
    parser.add_argument('--timeout', type=int, default=120, help='Per-suite limit in seconds, 10–300')
    parser.add_argument('--report', type=Path, help='Optional NEW UTF-8 JSON report; existing reports are never replaced')
    args = parser.parse_args()
    if not 10 <= args.timeout <= 300:
        parser.error('--timeout must be between 10 and 300 seconds')
    selected = suites(args.group)
    missing = [name for _, name in selected if not (DIRECTORY/name).is_file()]
    if missing:
        parser.error('Missing reviewed test sources: '+', '.join(missing))
    if args.list:
        print('\n'.join(f'{engine}: {name}' for engine, name in selected))
        return 0
    (ROOT/'cache/testing').mkdir(parents=True, exist_ok=True)
    if args.report and args.report.exists():
        parser.error('Report already exists; choose a new report path')
    node = args.node or shutil.which('node')
    if any(engine == 'node' for engine, _ in selected) and not node:
        parser.error('Node.js is required for UI fixtures; provide --node or use --group backend')
    environment = {**os.environ, 'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8',
        'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(ROOT), 'LOCAL_AI_STUDIO_HOME':str(ROOT)}
    rows = []
    for engine, name in selected:
        command = ([sys.executable, '-B', str(DIRECTORY/name)] if engine == 'python'
            else [node, '--test', '--test-reporter=tap', str(DIRECTORY/name)])
        started = time.monotonic()
        try:
            completed = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True,
                text=True, encoding='utf-8', errors='replace', timeout=args.timeout)
            output = completed.stdout+completed.stderr
            row = {'suite': name, 'engine': engine, 'passed': completed.returncode == 0,
                'exit_code': completed.returncode}
            pattern = r'Ran (\d+) tests?' if engine == 'python' else r'# tests (\d+)'
            count = re.search(pattern, output)
            row['checks'] = int(count.group(1)) if count else None
            skipped = re.search(r'skipped[= ](\d+)', output)
            row['skipped'] = int(skipped.group(1)) if skipped else 0
            if not row['passed']:
                row['failure_output'] = output[-8000:]
        except subprocess.TimeoutExpired:
            row = {'suite': name, 'engine': engine, 'passed': False,
                'exit_code': None, 'checks': None, 'skipped': 0, 'failure_output': 'Per-suite timeout'}
        row['elapsed_seconds'] = round(time.monotonic()-started, 3)
        rows.append(row)
        print(('PASS ' if row['passed'] else 'FAIL ')+name+f" ({row['elapsed_seconds']:.2f}s)", flush=True)
        if not row['passed']:
            print(row['failure_output'], flush=True)
    result = {'schema': 1, 'finished_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'group': args.group, 'suite_count': len(rows), 'passed': all(row['passed'] for row in rows),
        'checks': sum(row['checks'] or 0 for row in rows), 'skipped': sum(row['skipped'] for row in rows),
        'scope': 'Reviewed isolated-process software fixtures; no model inference, live-service controls or browser certification',
        'suites': rows}
    if args.report:
        with args.report.open('x', encoding='utf-8') as file:
            json.dump(result, file, ensure_ascii=False, indent=2)
            file.write('\n')
    print(f"{sum(row['passed'] for row in rows)}/{len(rows)} suites passed; "
        f"{result['checks']} checks, {result['skipped']} skipped.", flush=True)
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
