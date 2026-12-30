"""Small read-only runtime readings shared across threaded HTTP requests.

CPU usage is measured between calls, never by a blocking interval or a
thread-local psutil.cpu_percent baseline. No processes or settings are changed.
"""
import math
import threading
import time

import psutil

_LOCK = threading.Lock()
_CPU_INTERVAL = 1.0
_POWER_INTERVAL = 10.0
_cpu_at = None
_cpu_baseline = None
_cpu_value = None
_power_at = None
_power_value = None


def _cpu_reading(at):
    global _cpu_at, _cpu_baseline, _cpu_value
    if _cpu_at is not None and at >= _cpu_at and at - _cpu_at < _CPU_INTERVAL:
        return _cpu_value
    backwards = _cpu_at is not None and at < _cpu_at
    _cpu_at = at
    try:
        times = psutil.cpu_times()
        fields = tuple(times._fields)
        values = tuple(float(value) for value in times)
        if 'idle' not in fields or any(not math.isfinite(value) or value < 0 for value in values):
            raise ValueError('Unavailable CPU counters')
        previous = _cpu_baseline
        _cpu_baseline = (fields, values)
        _cpu_value = None
        if backwards or previous is None or previous[0] != fields:
            return None
        deltas = {field: current - old for field, current, old in zip(fields, values, previous[1])}
        if any(value < 0 for value in deltas.values()):
            return None
        # On Windows psutil includes interrupt/DPC counters in its total.
        # Linux guest counters are already included in user/nice counters.
        total = sum(deltas.values()) - deltas.get('guest', 0) - deltas.get('guest_nice', 0)
        busy = total - deltas['idle'] - deltas.get('iowait', 0)
        if math.isfinite(total) and math.isfinite(busy) and total > 0 and 0 <= busy <= total:
            _cpu_value = round(busy / total * 100, 1)
        return _cpu_value
    except Exception:
        # Do not present a previous valid reading as a successful new sample.
        _cpu_baseline = None
        _cpu_value = None
        return None


def _power_reading(at):
    global _power_at, _power_value
    if _power_at is not None and at >= _power_at and at - _power_at < _POWER_INTERVAL:
        return _power_value
    _power_at = at
    _power_value = None
    try:
        battery = psutil.sensors_battery()
        if battery is None or not isinstance(battery.power_plugged, bool):
            return None
        percent = battery.percent
        if isinstance(percent, bool) or not isinstance(percent, (int, float)) or not math.isfinite(percent) or not 0 <= percent <= 100:
            percent = None
        _power_value = {'plugged_in': battery.power_plugged,
                        'percent': float(percent) if percent is not None else None}
    except Exception:
        pass
    return _power_value


def snapshot():
    """Return bounded CPU/power fields; unavailable readings remain null."""
    with _LOCK:
        at = time.monotonic()
        cpu = _cpu_reading(at)
        power = _power_reading(at)
        # Prevent callers from mutating the cached battery dictionary.
        return {'cpu_percent': cpu, 'power': dict(power) if power is not None else None}
