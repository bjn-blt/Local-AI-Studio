# Native installation

Local AI Studio runs locally on Windows, macOS and Linux. The interface opens in
your ordinary browser at `http://127.0.0.1:8002`; the queue, selected engines and
model files run on the same computer. No Docker, account, cloud inference,
administrator access or automatic login service is required.

The native distribution is a **preview** until its OS-specific clean-install CI
and hardware acceptance checks pass. Windows development checks are not evidence
that a Mac or Linux installer was actually executed. The public archives contain no model weights.

## Choose your download

| Computer | Release archive | Install entry point | Installed start entry |
|---|---|---|---|
| Windows 10/11 x64 | `Local-AI-Studio-windows-x86_64.zip` | `Setup.exe` in native CI builds; `Install.cmd` fallback | `Start Local AI Studio.cmd` |
| Mac with Apple Silicon | `Local-AI-Studio-macos-arm64.zip` | `Install.command` | `Local AI Studio.app` or `Start Local AI Studio.command` |
| Intel Mac | `Local-AI-Studio-macos-x86_64.zip` | `Install.command` | Same as Apple Silicon |
| Linux x64, glibc | `Local-AI-Studio-linux-x86_64.zip` | `sh Install.sh` | `Start Local AI Studio.sh` or `.desktop` |
| Linux ARM64, glibc | `Local-AI-Studio-linux-arm64.zip` | `sh Install.sh` | Same as Linux x64 |

Extract the **whole ZIP** before running its installer. Compare the archive's
SHA-256 with the release checksum. Source-only archives include installer scripts. The Windows release ZIP also
includes Setup.exe. Only builds made with `--bundle-uv` contain the bootstrap tool. You can also run the installer scripts from a source checkout.

Unsigned previews may trigger Windows SmartScreen or macOS Gatekeeper. Review
the source/checksum and follow the operating system's per-file approval flow;
do not disable security protections globally. If a local PowerShell script is
blocked, use the compiled `Setup.exe`, or inspect and unblock that specific
download before using the script. There is no execution-policy bypass.

On macOS, a downloaded `.command` may require making it executable after ZIP
extraction. Terminal fallback: `sh Install.command`. Linux requires a desktop
session for native folder dialogs; a headless machine can use the default output
folder and API. Supported minima and engine restrictions are described in
[Native compatibility](native-compatibility.md).

## What installation does

The installer shows the local installation choice and requires `INSTALL` (or
explicit `--accept` for a scripted setup). It verifies uv 0.13.3 against pinned
official release SHA-256, uses uv's managed and verified CPython 3.12.15, and
installs hash-locked binary wheels into `environments/studio`. It does not change
global Python, PATH, shell profiles, power settings, security policy or login
items. Nothing starts automatically after setup.

Default installation folders:

| OS | Private installation and data folder |
|---|---|
| Windows | `%LOCALAPPDATA%\Local AI Studio` |
| macOS | `~/Library/Application Support/Local AI Studio` |
| Linux | `${XDG_DATA_HOME:-~/.local/share}/local-ai-studio` |

The installer refuses to overwrite an installation. To choose another fresh
folder, use `scripts\native\install.ps1 -HomePath "D:\Studio" -Accept`, or
`sh Install.sh --home "/my/new/studio" --accept`. Paths containing redirected
folders/junctions/symlinks are refused. Windows launchers use relative ASCII
commands, so non-English user account names do not depend on a console code page.

The verified uv bootstrap archive is 14–17 MB, depending on the OS. Allow up to
200 MiB for managed Python download/unpacking, plus the core wheels. The plan
lists exact uv bytes and core wheel upper bounds. A 75 GiB free-disk reserve is
retained for normal installations and model/runtime downloads. A transient
bootstrap Python cache remains in the user's cache directory; the installed
application's Python lives under its own `apps/python`, not in that cache.

Core installation provides the UI, persistent queue, files/results, resource
readings, registered-model exploration and deterministic image recoloring.
**It does not silently download models or claim unavailable engines are ready.**

## Start and stop

Open the installed Start launcher. It starts only Studio's owned queue service
and opens the browser after the service is ready. Engines start when needed.
The Stop launcher stops the owned queue only after its ordinary active-job
guards; it does not stop existing unrelated software. Native service ownership
uses executable/start-time/root checks. Windows launches detach through WMI;
macOS/Linux use an independent process session, so closing a chat or terminal
does not take the service down.

Advanced control, using the installation's Python:

```sh
python scripts/automation/native_services.py status all --root "/path/to/studio"
python scripts/automation/native_services.py start dashboard --root "/path/to/studio" --open
python scripts/automation/native_services.py stop dashboard --root "/path/to/studio"
```

The examples use `python` as shorthand for `environments/studio/bin/python`
(macOS/Linux) or `environments\studio\Scripts\python.exe` (Windows).

## Add engines and models

In the app, open **Models and Automations → Models → Manage models → Install
engines and models**. First install the relevant engine, then its model pack.
Review displays download size, runtime requirement, license and listed
restrictions. Accepting the plan starts a local background operation without
running a model. Existing files, model tags and working runtimes are preserved.

Use the model-pack list/plan before installation. A plan identifies the actual
model revision, licenses, exact download bytes, platform/runtime requirements
and storage destination. Model downloads remain separate from app updates.
Unknown third-party architectures still require a reviewed adapter; importing a
weight file does not make arbitrary Python model code executable.

For Ollama text/embedding models, install the private pinned engine first:

```sh
python scripts/native/runtimes.py plan ollama --root "/path/to/studio"
python scripts/native/runtimes.py install ollama --root "/path/to/studio" --accept
python scripts/native/model_packs.py list --root "/path/to/studio"
```

Ollama 0.40.6 is about 174 MB on Mac, 1.44–1.56 GB on Linux, and 1.47 GB on
Windows. Its official archive SHA-256 and size are pinned. Its libraries unpack
only into `apps/native/ollama/0.40.6`; it is not installed as a global service or
added to PATH. Existing runtime selections are never switched automatically.
Optional speech/Comfy environments have their own platform-specific pinned
plans. See the model-pack CLI `--help` and [Models](models.md).

Choose files through the UI picker or drag/drop. Inputs are staged privately in
the cache; originals remain unchanged. Media saves to a selected folder, or by
default a unique task folder under this installation's `outputs`. Readable text
answers do not require an export folder. Historical file capabilities and job
records remain available while their referenced files remain intact.

Both n8n modes remain optional: connect to an existing instance, or explicitly
enroll a separately installed local n8n runtime into Studio's isolated profile.
The application does not bundle or silently reconfigure n8n. See the guided
Automations section and [n8n integration](n8n-integration.md).

## Interrupted setup, updates and removal

A failed dependency download leaves an `incomplete` installation receipt. Retry
the same installer/version with `--resume`; it verifies every copied source
hash and refuses altered files. An already installed application is never
overwritten by a fresh install. Use a new folder for a new preview, and export
needed results before migrating. **Automatic upgrades or database migration
between preview versions are not implemented.**

To remove an installation, stop its owned services and remove its exact private
folder after preserving wanted models/results/history. Optional bootstrap caches
can be removed separately. No registry uninstaller, system package or shell
profile cleanup is necessary. Existing n8n and user-selected result folders are
outside Studio's ownership and must not be removed with the app.

## Build and release

`scripts/release/build_native.py` builds a privacy-allowlisted ZIP and checksum
for each supported architecture. Default local builds download nothing;
`--bundle-uv` explicitly adds the 14–17 MB verified upstream bootstrap archive.
`.github/workflows/native.yml` runs software fixtures on five native runner
architectures, builds each archive, installs into a disposable fresh folder and
checks queue/UI/model/n8n/resource endpoints without model inference. Those
checks are designed to run after the clean source is hosted on GitHub; local
Windows fixture results must not be presented as already-passed GitHub jobs.

The workflow saves preview artifacts and checks the [MIT license](../LICENSE)
and [upstream notices](release-notices.md) on each run. It never publishes
a release. Stable distribution still requires hardware acceptance, platform
signing decisions and a review of third-party terms.

Bootstrap provenance: [uv installation](https://docs.astral.sh/uv/getting-started/installation/),
[managed Python](https://docs.astral.sh/uv/guides/install-python/),
[uv storage](https://docs.astral.sh/uv/reference/storage/),
[official Ollama releases](https://github.com/ollama/ollama/releases/tag/v0.40.6),
[GitHub native runners](https://docs.github.com/en/actions/reference/runners/github-hosted-runners).
