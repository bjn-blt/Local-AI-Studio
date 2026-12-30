# Local AI Studio

Run AI models on your own computer. Studio brings text, images, speech, music,
short video and 3D into one local web interface. Compare models, explore their
layers, and automate tasks with n8n.

**0.1.0-preview.1 · Windows, macOS and Linux · [MIT](LICENSE)**

This is an early preview. The core installer has been exercised on Windows x64
and Ubuntu x64 under WSL. macOS, Linux ARM64 and GPU support across devices
still need wider testing. Check [platform support](docs/native-compatibility.md)
before downloading large models.

## Quick start

1. Download the source ZIP or clone this repository. Extract the entire ZIP if applicable.
2. Run the installer for your computer. Approve the dependency downloads when prompted.
3. Open the installed launcher and visit [Local AI Studio](http://127.0.0.1:8002).

| Platform | Install | Start after installation |
|---|---|---|
| Windows x64 | `Install.cmd` or `Setup.exe` in the Windows release ZIP | `Start Local AI Studio.cmd` |
| macOS, Apple Silicon or Intel | `Install.command` or `sh Install.command` | `Local AI Studio.app` |
| Linux x64 or ARM64 with glibc | `sh Install.sh` | `Start Local AI Studio.sh` or the desktop launcher |

**Before installing**, allow for an internet connection and a **75 GiB free-space
reserve** after setup. This space is a safety margin, separate from the actual
download size. Studio installs its own Python environment under your user
account. No subscription, cloud API key or administrator access is required.

Studio starts with **no model weights installed**. Try image recoloring with
an image and a mask, or open **Models and Automations → Models → Manage models
→ Install engines and models**. Review an engine, install it, then choose a
compatible model pack. The panel shows sizes, requirements and license terms.
Models are optional and can take several gigabytes each.

Jobs run locally, one at a time. Read text answers in the queue and save media
to a chosen folder or the installation's `outputs` directory. Keep the service
on loopback. The API is intended for use on the same computer.

See [installation and removal](docs/native-installation.md),
[service controls](docs/native-service-controls.md) and the
[Studio guide](docs/studio.md).

## Project map

| Location | Purpose |
|---|---|
| `scripts/control-panel` | Web UI, queue players, model library and graph canvas |
| `scripts/automation` | HTTP APIs, persistent queue, fixed adapters, file storage and resource guards |
| `scripts/native` and `scripts/launch` | Native installers, explicit engine/model packs and independent service controls |
| `scripts/setup` and `configs` | Pinned dependency/model setup, manifests and inference presets |
| `scripts/benchmark/test*` | Software regression fixtures; model benchmarks are separate |
| `scripts/release` | Curated source export and private offline package/installer tools |
| `workflows` | ComfyUI graphs and inactive n8n workflow templates |
| `docs` | User/maintainer guides, integration limits and third-party notices |

Local `apps`, `environments` and `models` contain installed dependencies. `state`, `logs`, `cache`, `inputs`, `outputs`, `backups`, `downloads`, `dist` and historical validation reports are workstation data or evidence. Do not publish the whole installed folder.

## Integrations

- **Model exploration:** actual ONNX computation graphs use Netron. GGUF/Safetensors show stored tensor structure; opaque files and pipelines show registered components. Structure maps do not imply execution order.
- **n8n:** connect an existing instance or explicitly start a separate Studio-owned profile. The existing instance is never reconfigured or stopped. n8n itself is not bundled; exported workflows remain inactive until the user imports/runs them.
- **Files:** uploads use managed copies and registered artifact URLs. Original files, old task history and engine recovery files are preserved.

Read [the Studio guide](docs/studio.md), [models](docs/models.md), [model exploration](docs/model-explorer.md), [n8n](docs/n8n-integration.md) and [GPU execution](docs/gpu-execution.md).

## Development

Use Python 3.12 in an isolated environment and Node.js 24. Run the software
checks from the repository root. They use fixtures and require no model weights.

```sh
python -m pip install --require-hashes --only-binary=:all: -r configs/native-test-requirements.lock
python -B scripts/benchmark/run-software-tests.py
```

See [testing](docs/testing.md) for the scope of these checks and
[packaging](docs/release-packaging.md) for building a clean distribution.
Do not commit local data, credentials or model files.

## Author and license

Created by [@bjn-blt](https://github.com/bjn-blt). Local AI Studio's original
code is available under the [MIT License](LICENSE). You may use, modify and
redistribute it, including commercially, with the required notices.

Third-party code, model weights and optional engines retain their own terms.
See [third-party notices](docs/release-notices.md) before using or redistributing
those components.
