# Local AI Studio for Windows

This package contains a local task queue and web interface for the included text,
image, video, music, speech, transcription, search, geometry and experimental
research-model adapters. It uses local GPU workers with one heavy job at a time.
Model quality and resource needs vary; research outputs require review.

Read `docs/release-packaging.md` and `docs/release-notices.md` first. The full
`personal-offline` archive includes installed runtimes and model weights. The
small `core` archive is source/configuration only and cannot run by itself.

The Windows installer requires a new **C:\AI** destination, compatible hardware,
sufficient disk space and the recipient's explicit license acceptance. It refuses
an existing workspace and makes no global PATH, registry, driver, security-policy
or autostart changes. No user inputs, outputs, credentials or task history are
included. Only technical model/runtime receipts are retained for execution checks.

After installing the full offline archive, double-click **Start Local AI Studio.cmd**
under C:\AI. The web UI runs at **http://127.0.0.1:8002**. Services start independently
of any chat application. **Stop Local AI Studio.cmd** stops owned services when idle.
No inference or browser opens automatically during installation.

The archive is unsigned and intended as a private offline installed-files copy;
public redistribution has not been certified. Third-party licenses/notices remain
applicable. Included manifests verify bytes, not publisher authenticity. No n8n
credentials or existing n8n database/service is included or replaced.
