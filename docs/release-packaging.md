# Building Local AI Studio

## Public distributions

Build from a clean source checkout with Python 3.12. For each archive use a new
output path. These commands retain the MIT license, third-party notices, pinned
Netron assets and test fixtures. They exclude the Git history, model weights,
installed environments, private reports, inputs, outputs and runtime profiles.

```sh
python -B scripts/release/build_package.py build --profile public-source --output dist/Local-AI-Studio-GitHub-source.zip
python -B scripts/release/build_package.py verify --output dist/Local-AI-Studio-GitHub-source.zip
python -B scripts/release/build_native.py --platform linux-x86_64 --output dist/Local-AI-Studio-linux-x86_64.zip
```

Native targets are `windows-x86_64`, `macos-arm64`, `macos-x86_64`,
`linux-x86_64` and `linux-arm64`. The Windows build can include a compiled
bootstrap via `--windows-setup`. See [native installation](native-installation.md)
and the [native CI workflow](../.github/workflows/native.yml).

Use the source repository for GitHub. Attach verified native ZIPs and their
SHA-256 checksums to a preview release after checking the matching native CI jobs.
Never push an installed workstation or its original Git history. An ignore file
does not remove previously tracked content. Review [third-party terms](release-notices.md)
before redistributing software or models.

## Private installed-files packages

`scripts/release/build_package.py` builds actual ZIP64 archives from a strict
selection of project source, runtime trees and installed model trees. It reads
installed files only and never downloads or starts an application. `core` is a
small source/configuration package, also including software test sources.
`personal-offline` additionally includes the
required isolated runtimes, original upstream source/notices and installed model
files; it is intended for the owner's private offline recovery/testing until the
onward-distribution checklist in `release-notices.md` is closed.

This is an installer for **C:\AI**, not a portable application. Production service
allowlists, Python environment homes and numerous launchers intentionally use that
prefix. The installer preserves it and recreates only the known versionless Python
junction. A different extraction folder is useful for inspecting source/files, but
the installed services will continue to expect C:\AI.

On a recipient machine, use 64-bit Windows10/11 and a compatible NVIDIA GPU/driver
for GPU inference. The original validated machine has 6GiB VRAM/16GiB RAM; these
are a tested baseline, not a guarantee for every selected model or workload. The
installer reserves75GiB beyond unpacked package bytes. Store the large ZIP64 on a
filesystem supporting files above4GiB, such as NTFS or exFAT. Keep archive size and
extracted size in mind when both live on the same drive.

Build and check (from the workspace, using its existing interpreter):

```powershell
& C:\AI\environments\whisper\Scripts\python.exe C:\AI\scripts\release\build_package.py plan --profile personal-offline --output C:\AI\dist\offline-plan.json
& C:\AI\environments\whisper\Scripts\python.exe C:\AI\scripts\release\build_package.py build --profile personal-offline --output C:\AI\dist\Local-AI-Studio-offline.zip
& C:\AI\environments\whisper\Scripts\python.exe C:\AI\scripts\release\build_package.py verify --output C:\AI\dist\Local-AI-Studio-offline.zip
```

The builder refuses an existing output and checks available disk before creating
an archive. Files are sorted, timestamps normalized and each member receives a
SHA-256/size entry in `package-manifest.json`. Source changes during copying fail
the build. A full byte verification is intentionally performed once after each
large build; it checks every archived payload member without extracting it.

Copy the archive and `Local-AI-Studio-Setup.exe` to the recipient together. The
small .NET bootstrap shows the included terms, requires typing ACCEPT, and
verifies/extracts only the bundled portable PowerShell and installer into its
private temporary folder before running the full installer. Its C# source is
included. It needs no system PowerShell policy change or preinstalled Python.
On a machine with a trusted PowerShell session, read the
notices with the installer, verify if desired, then explicitly accept terms and
install using a trusted local PowerShell session:

```powershell
.\install_package.ps1 -PackagePath .\Local-AI-Studio-offline.zip -ShowLicenses
.\install_package.ps1 -PackagePath .\Local-AI-Studio-offline.zip -VerifyOnly
.\install_package.ps1 -PackagePath .\Local-AI-Studio-offline.zip -AcceptLicenses
```

The supplied `Install Local AI Studio.cmd` is an optional interactive entry point.
It shows the notices and requires the recipient to type ACCEPT before installation.
It calls the same supplied bootstrap and keeps Windows' existing execution
policy. No bypass, administrator privilege or signing certificate is purchased.

The installer uses Windows/.NET ZIP support, so it does not need a preinstalled
Python or a network connection. It validates member names, case collisions,
declared byte counts, hashes, junction allowlists and the disk reserve. It refuses
an existing target directory, including an existing AI workspace; it never merges
or overwrites an installation. Extraction stages beside the destination and commits
only after all payload hashes pass. A failed staging tree is retained for inspection.
It never registers a service or starts inference. Afterwards the human can use
`C:\AI\Start Local AI Studio.cmd`; services retain the independent WMI launcher.

`-ExtractOnly -Target <new empty-path>` supports safe inspection/fixture extraction
at another prefix. It does not rewrite application paths or claim a portable install.
No automatic uninstaller is provided: user results may exist after installation,
so deleting a populated workspace is intentionally not an installer operation.

Privacy boundary: inputs, outputs, queue/file databases, logs, caches, download
archives, personal backups, hardware inventories, benchmark results, Git metadata,
n8n credentials/state and all user-profile directories are excluded. Only the known
original ComfyUI hook source backup is retained, because the existing safe hook
installer requires it. Technical model/runtime receipts are regenerated without
approval history, hardware measurements or inference-output evidence. Runtime
package license/notice files remain intact. New personal adapters/training folders
are not an offline-release source.

Clean-install evidence must be reported accurately: small extraction fixtures prove
path/hash/no-overwrite behavior, and archived environment bytes can be verified;
neither proves a complete fresh-machine GPU inference run. The already-running
workstation must not be replaced to simulate a clean installation.
