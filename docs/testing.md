# Software testing

Use `scripts/benchmark/run-software-tests.py` for the reviewed software suite. Each
fixture file runs in a separate process, with bounded time and a failing exit code
for failures/timeouts. The runner does not discover arbitrary benchmarks, generate
model outputs, start/stop application services or import real n8n workflows.

```sh
# Use a private Python 3.12 environment with the locked test dependencies.
python -m pip install --require-hashes --only-binary=:all: -r configs/native-test-requirements.lock
python -B scripts/benchmark/run-software-tests.py --report software-tests.json
```

Choose `--group backend`, `--group ui` or `--group release` for a smaller selection.
`--list` lists sources without importing/running them; `--node` selects Node.js.
`--report <new-path.json>` writes a new report and refuses existing files.

Fixtures need Python 3.12 with `psutil`, `numpy`, `Pillow`, `av` and `scipy`, plus Node.js for UI
checks. The existing Windows workstation's ComfyUI environment also contains these dependencies;
using it does not start ComfyUI or load a model. Python `unittest` and Node
`node:test` are used, with no extra testing framework. Keep future dependencies
isolated rather than installing into an application-bundled interpreter.

| Area | Important checks |
|---|---|
| Queue/files | Contracts, captured settings, retry provenance, calendar paging, uploads, hash ownership, result delivery and default output folders |
| Resource recovery | Low-RAM waits/cancellation and atomic diagnostic writes, using fixture readings rather than forced real memory pressure |
| n8n | Owned/external boundaries, health checks, redirects, transient keys, inactive templates and import request contracts |
| Model software | Manifest constraints, corrupt-weight admission, supported imports and bounded metadata parsing without inference |
| Explorer/Netron | Navigation, stale-response cleanup, asset boundaries and a tiny ONNX parser fixture |
| Web UI | Form resets, stable media DOM, filters, import flow, encoding and graph controls in source-level DOM fixtures |
| Packaging | Allowlist privacy, reproducibility, hashes, unsafe paths, disk reserve and disposable Windows extraction/no-overwrite fixtures |

Queue imports are read-only: storage/schema creation occurs during explicit
service initialization. Tests use temporary databases/files and mock external
engines. Storage fixtures live under canonical `cache/testing` in the checkout;
they do not open a workstation's job databases, outputs, models or runtime profiles.
The reviewed source export contains the needed configuration and pinned Netron
assets. A sparse synthetic SDXL file tests actual header/payload admission without
an installed checkpoint. Upload tests still run the real image decoder through the
test interpreter. Legacy-contract cases explicitly select that compatibility path;
native selection/provider cases exercise the new platform contracts separately.

Fixture disk readings isolate small test data from the production 75 GiB reserve;
explicit reserve-failure tests remain. Disposable package fixtures use a zero-reserve
function argument. The legacy PowerShell fixture checks the real reserve refusal on low-space Windows runners and extraction when space permits. Actual native resource
readings and queue/file/ownership guards are retained. Windows sharing and legacy
PowerShell extraction cases run only on Windows; their OS-specific skips on POSIX
do not mean those Windows behaviors were tested there.

`.github/workflows/native.yml` runs the software suite on Windows, macOS and Linux
and builds/clean-installs native previews in disposable runner directories. This
workflow must actually pass on those hosts before the resulting artifacts are
treated as platform-verified. A Windows-only local run cannot certify Mac/Linux
drivers, native dialogs, signing, or GPU inference.

Separate acceptance checks remain: browser rendering/keyboard/fullscreen/native
chooser behavior, real existing-instance n8n authentication using a user-supplied
key, clean-host installation outside CI, sustained load and public-network security.
Model quality is outside this suite. Historical `reports` are workstation evidence,
not bundled test inputs.
