# Local AI Studio development

This is the clean cross-platform source repository, separate from any installed workstation.
Read README.md, docs/native-installation.md, docs/native-compatibility.md and docs/testing.md.
Use scripts/benchmark/run-software-tests.py for software checks; do not run model benchmarks or download model packs implicitly.
Use explicit UTF-8. Preserve queue history, stable media players, file hash/ownership guards, loopback-only services, resource guards and sentence-case monochrome UI.
Models and optional engines are per-installation data and never belong in this repository.
Never commit user outputs, inputs, queue databases, runtime profiles, credentials, private reports or downloaded weights.
Native install/packaging commands must preserve existing installations and require explicit review before downloads.
Preserve the MIT license for Studio and the upstream notices in docs/release-notices.md.
Do not claim target-platform hardware or visual acceptance from simulated tests. Check the actual native CI results before distributing release builds.
