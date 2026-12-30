"""Cheap, read-only runtime ranges for the local Studio queue.

These are planning hints, not measured remaining time or service guarantees.
No files, models or subprocesses are opened or changed by estimate().
The caller supplies a bounded recent history snapshot when it is available.

Baseline provenance (already saved local measurements, not re-run here):
* benchmarks/results/image-benchmarks.json: 768/1024 inference ~6-14 s.
* benchmarks/results/video-baseline.json: 17/49-frame inference ~15-18 s.
* benchmarks/results/music-planner-baseline.json: 10 s output ~19-23 s.
* benchmarks/results/3d-basic-baseline.json: octree128 inference ~12.5 s.
* benchmarks/results/upscaler-baseline.json: 512 -> 1024 ~1.7-3 s.
* benchmarks/results/studio-completion.json: complete 2-scene animated,
  narrated/music pipeline ~232 s; TTS ~7-10 s; ASR ~6-26 s, recolor <1 s.
* reports/first-model-validation.md: first text request ~132 s; warm ~38 tok/s.
* reports/research-model-trials.json: Laya ~50 s, NCM ~12 s, including loading.

Broad baseline ranges below add cold service/model startup and uncertainty;
they are deliberately not presented as the benchmark timings themselves.
"""
from datetime import datetime
from itertools import islice
import json
import math
from statistics import median


MAX_HISTORY = 128
MAX_SAMPLES = 8
# Default UI workload: 768 image; 512x320/49-frame video; 10 s music;
# 30-word speech; 30 s ASR; 2-scene balanced pipeline with animation/music.
# Each tuple is low, high, fixed-startup share. Only the variable share scales.
BASELINES = {
    'text': (10, 150, .55), 'image': (25, 100, .55),
    'video': (35, 140, .55), 'music': (30, 115, .65),
    'tts': (6, 40, .65), 'asr': (6, 75, .65),
    'pipeline': (150, 450, .25), '3d': (25, 150, .50),
    'upscale': (10, 55, .70), 'mesh_cleanup': (3, 90, .10),
    'search': (5, 45, .70), 'recolor': (1, 6, .15),
    'decision': (12, 100, .80), 'ncm': (8, 40, .75),
    'service': (1, 35, .90),
}


def _mapping(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and len(value) <= 262144:
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except (ValueError, TypeError):
            pass
    return {}


def _number(value, default, low=.01, high=1000000):
    try:
        fallback = float(default)
        if not math.isfinite(fallback):
            fallback = 1.0
    except (ValueError, TypeError, OverflowError):
        fallback = 1.0
    try:
        number = float(value)
        return min(high, max(low, number)) if math.isfinite(number) else fallback
    except (ValueError, TypeError, OverflowError):
        return fallback


def _enabled(value, default=True):
    if value is None:
        return default
    return value not in (False, 0, 'false', 'False', '')


def _text_length(value):
    return len(value) if isinstance(value, str) else 0


def _audio_seconds(payload, result=None):
    for source in (payload, _mapping(result), _mapping(_mapping(result).get('result'))):
        for key in ('audio_seconds', 'audio_duration_seconds', 'input_duration_seconds', 'duration_seconds'):
            if key in source:
                return _number(source[key], 30, .1, 7200)
    return None


def _work(kind, payload, result=None):
    """Relative variable work, separate from fixed interpreter/model startup."""
    n = lambda key, default, low=.01, high=1000000: _number(payload.get(key), default, low, high)
    area = n('width', 768) * n('height', 768) / (768 * 768)
    if kind == 'image':
        work = area * (.55 + .45 * n('denoise', 1, .1, 1))
    elif kind == 'video':
        work = (n('width', 512) * n('height', 320) / (512 * 320)) * (n('frames', 49) / 49) ** .8
    elif kind == 'music':
        work = (n('seconds', 10, 1, 600) / 10) ** .7
    elif kind == 'text':
        prompt = max(32, _text_length(payload.get('prompt'))) / 4
        work = .65 * n('max_tokens', 256, 1, 32768) / 256 + .20 * n('context', 2048, 128, 131072) / 2048 + .15 * prompt / 128
        if payload.get('image'):
            work += .7
    elif kind == 'tts':
        text = payload.get('text')
        # Character component also gives a useful bound for text with few spaces.
        words = max(len(text.split()), len(text) / 8) if isinstance(text, str) else 30
        work = max(1, words) / 30 / n('speed', 1, .1, 5)
    elif kind == 'asr':
        work = (_audio_seconds(payload, result) or 30) / 30
        if payload.get('task') == 'translate_via_text':
            work += 1
        if payload.get('model', 'turbo') == 'small':
            work *= 1.4
    elif kind == 'pipeline':
        # Planning/export + per-scene image, narration, ASR + optional animation,
        # then optional music. Quality currently aliases balanced in the engine.
        fast = payload.get('preset', 'balanced') == 'fast'
        scene = (30 if fast else 42) + 22
        if _enabled(payload.get('animate')):
            scene += 20 if fast else 38
        work = (35 + n('scenes', 2, 1, 4) * scene + (40 if _enabled(payload.get('music')) else 0)) / 279
    elif kind == '3d':
        work = (n('octree', 128, 32, 1024) / 128) ** 1.8
        if not _enabled(payload.get('cleanup')):
            work *= .7
    elif kind in ('upscale', 'recolor'):
        work = n('input_width', payload.get('width', 512)) * n('input_height', payload.get('height', 512)) / (512 * 512)
    elif kind == 'mesh_cleanup':
        work = (n('triangles', 200000, 1, 10000000) / 200000) ** .7
    elif kind == 'decision':
        chars = sum(_text_length(payload.get(key)) for key in ('state', 'question', 'options'))
        work = min(max(32, chars) / 4, n('max_length', 1024, 32, 8192)) / 128
    elif kind == 'ncm':
        work = min(512, max(32, _text_length(payload.get('article')) / 4)) / 256
    elif kind == 'search':
        work = max(16, _text_length(payload.get('query'))) / 64
    else:
        work = 1
    tuning=_mapping(payload.get('tuning'))
    baseline_steps={'image':4,'video':8,'music':8,'3d':8}.get(kind)
    if baseline_steps and 'steps' in tuning:
        work*=_number(tuning['steps'],baseline_steps,1,64)/baseline_steps
    return min(32, max(.05, work))


def _legacy_mode(kind, payload):
    """Do not calibrate incompatible CPU/GPU, translation or cached workloads."""
    if kind == 'text':
        return bool(payload.get('image')), bool(payload.get('json'))
    if kind == 'asr':
        return payload.get('device', 'cuda'), payload.get('model', 'turbo'), payload.get('task', 'transcribe')
    if kind == 'tts':
        return payload.get('device', 'cuda'), payload.get('lang', 'en-us')
    if kind == 'pipeline':
        return _enabled(payload.get('animate')), _enabled(payload.get('music')), bool(payload.get('resume'))
    if kind == '3d':
        return _enabled(payload.get('cleanup'))
    if kind == 'decision':
        return payload.get('decision_type', 'choice')
    return None


def _mode(kind,payload):
    # Different weights and stage combinations are separate timing populations.
    # Keep steps out of this signature: the work estimate scales them directly.
    tuning={key:value for key,value in _mapping(payload.get('tuning')).items() if key!='steps'}
    return (_legacy_mode(kind,payload),payload.get('model_id'),json.dumps(tuning,sort_keys=True),
            json.dumps(_mapping(payload.get('stage_models')),sort_keys=True),json.dumps(_mapping(payload.get('stage_tuning')),sort_keys=True))


def _paused(job):
    # Do not search input/settings strings: user-authored text is not telemetry.
    stack = [_mapping(job.get(key)) for key in ('memory', 'progress', 'result', 'runtime', 'timing')]
    pause_keys = ('paused_seconds', 'ram_wait_seconds', 'memory_wait_seconds', 'waited_seconds',
                  'ram_paused', 'memory_paused', 'waiting_memory')
    stack.append({key: job[key] for key in pause_keys if key in job})
    for _ in range(96):
        if not stack:
            break
        item = stack.pop()
        if item.get('stage') in ('waiting_memory', 'waiting_for_ram') or item.get('state') in ('waiting', 'resumed', 'paused'):
            return True
        for key in ('paused_seconds', 'ram_wait_seconds', 'memory_wait_seconds', 'waited_seconds'):
            if _number(item.get(key), 0, 0) > 0:
                return True
        if any(item.get(key) is True for key in ('ram_paused', 'memory_paused', 'waiting_memory')):
            return True
        stack.extend(value for value in item.values() if isinstance(value, dict))
    return False


def _elapsed(job):
    try:
        start = datetime.fromisoformat(job['started'].replace('Z', '+00:00'))
        finish = datetime.fromisoformat(job['finished'].replace('Z', '+00:00'))
        seconds = (finish - start).total_seconds()
        return seconds if math.isfinite(seconds) and .05 <= seconds <= 3600 else None
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
        return None


def estimate(kind, payload, history=()):
    """Return a rough active runtime range, excluding queue/RAM waiting time.

    `history` is recent-first job dictionaries, not paths or benchmark records.
    Captured settings supply effective defaults; explicit job input wins. At most
    128 records and the 8 nearest compatible workloads affect calibration.
    """
    payload = _mapping(payload)
    low, high, fixed = BASELINES.get(kind, (10, 180, .60))
    work = _work(kind, payload)
    scale = fixed + (1 - fixed) * work
    low *= scale
    high *= scale
    samples = []
    resume = kind == 'pipeline' and bool(payload.get('resume'))
    if not resume:
        for job in islice(history or (), MAX_HISTORY):
            if not isinstance(job, dict) or job.get('kind') != kind or job.get('status') != 'completed' or job.get('error'):
                continue
            result = _mapping(job.get('result'))
            if result.get('error') or result.get('passed') is False or _paused(job):
                continue
            seconds = _elapsed(job)
            if seconds is None:
                continue
            settings = _mapping(job.get('settings'))
            previous = {**_mapping(settings.get('values')), **_mapping(job.get('input'))}
            if _mode(kind, previous) != _mode(kind, payload) or (kind == 'pipeline' and previous.get('resume')):
                continue
            prior_work = _work(kind, previous, result)
            ratio = work / prior_work
            if not .5 <= ratio <= 2:
                continue
            prior_scale = fixed + (1 - fixed) * prior_work
            samples.append((abs(math.log(ratio)), seconds * scale / prior_scale))
    selected = [seconds for _, seconds in sorted(samples, key=lambda item: item[0])[:MAX_SAMPLES]]
    count = len(selected)
    if selected:
        middle = median(selected)
        # Retain a cold-start allowance even if all recent examples were warm.
        low = min(low, min(selected) * .75)
        high = max(high * .75, middle * 1.6, max(selected) * 1.25)
        confidence = 'moderate' if count >= 4 else 'low'
        basis = f'Recent comparable completed runs ({confidence} confidence)'
    else:
        basis = 'Local benchmark-based heuristic (low confidence)'
    note = 'Rough runtime after starting, including model loading; excludes queue and RAM waits. Cold starts and other apps can change it.'
    if payload.get('model_id') and not selected:
        note += ' This selected model has no comparable completed local runs yet; its range is provisional.'
    if kind == 'asr' and _audio_seconds(payload) is None:
        note += ' Audio length is unknown; the initial range assumes about 30 seconds of audio.'
    if kind in ('upscale', 'recolor') and not (payload.get('input_width') or payload.get('width')):
        note += ' Input image dimensions are unknown.'
    if resume:
        low = 1
        note += ' Checkpoint reuse is unknown until verification; fully reusable work can finish in seconds.'
    if kind == 'pipeline':
        note += ' Includes planning, scene generation, speech, subtitles and export; this is processing time, not video length.'
    # Whole seconds and broad ranges intentionally avoid false precision.
    low = max(1, int(math.floor(low)))
    high = max(low + 1, int(math.ceil(high)))
    return {'low_seconds': low, 'high_seconds': high, 'basis': basis, 'samples': count, 'note': note}
