# Native service controls

Studio's shared Python coordinator runs natively on Windows, macOS and Linux.
The web interface remains local at `http://127.0.0.1:8002`. Installation launchers
invoke `scripts/automation/native_services.py` using the private `studio` Python
environment; no Docker, system daemon, administrator account or startup entry is
required.

## Commands

From the installed directory:

```sh
# macOS/Linux; on Windows use environments\studio\Scripts\python.exe.
environments/studio/bin/python scripts/automation/native_services.py start dashboard --open
environments/studio/bin/python scripts/automation/native_services.py status all
environments/studio/bin/python scripts/automation/native_services.py stop all
```

`--root <directory>` selects an installation from a local launcher. It is never
accepted from a web request. Supported service names are `dashboard`, `llm`,
`comfyui`, `speech`, and `n8n-owned`. `start all` intentionally starts only the
small coordinator; model engines start when needed. Missing optional runtime
packs produce actionable errors rather than pretending that an engine is ready.

`configs/native-runtime.json` records enrolled native executable paths and the
requested compute backend (`auto`, `cuda`, `mps` or explicit `cpu`). Runtime paths
come from local setup, never from model manifests or HTTP request commands.
Ollama uses its own native GPU backend; ComfyUI's installed Torch runtime is
probed before its command is built. CUDA flags are not passed on Apple Silicon.
Unsupported CUDA-specific presets are explicitly rejected. A native launcher
does not make every third-party model/operator compatible with every GPU.

## Ownership and lifecycle

All services bind fixed loopback ports. A busy unrecorded port is not adopted or
terminated. Each owned process record captures its executable, PID and creation
time. Listener ownership is checked before readiness or shutdown, including
same-user native `lsof` fallback when macOS restricts the Python socket table.
Windows uses WMI to launch a standard-library bootstrap outside the invoking
application's Windows job. macOS/Linux create a separate session. Standard input
is closed and output goes to per-service files under `logs`.

Per-service locks prevent overlapping lifecycle actions. GPU-engine transitions
share the same GPU job lock as workers. Busy queue/ComfyUI jobs are not stopped;
owned n8n uses its authenticated idle-only graceful shutdown. Unresponsive
services are left recorded for diagnosis rather than forcibly killed. Existing
external n8n is never controlled or inspected through local profile files.

Service environments retain native desktop paths and NVIDIA discovery variables,
but discard inherited Python hooks, Node options, n8n credentials, proxy settings
and model-download configuration. Offline model/cache directories belong to the
installation. No registry, global PATH, firewall, power or security policy is
changed. The established `C:\AI` Windows workstation retains its already
validated PowerShell launchers; fresh roots use the native controller.

## Verification boundaries

Software fixtures cover fixed commands, loopback flags, detach options, process
identity, occupied ports, busy shutdown, isolated environments, the macOS socket
fallback and n8n enrollment hashes. They do not certify real macOS/Linux GPU
drivers, graphical dialogs or every optional third-party inference engine.
Cross-platform release CI and real hardware acceptance are separate checks.
