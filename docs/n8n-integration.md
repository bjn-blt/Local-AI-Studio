# n8n integration

Studio supports a user-owned external n8n instance and a separate local optional
n8n instance. Both submit ordinary Studio jobs and poll their saved results. GPU
work still uses the existing FIFO, mutex, model profiles and memory guards.

## Native Windows, macOS and Linux

The connector and isolated optional profile support all three operating systems.
Studio does not install or bundle n8n. Install a compatible native Node.js/n8n
runtime separately, then explicitly enroll it. From the Studio installation
directory, using its core Python environment:

```sh
# macOS/Linux; on Windows use environments\studio\Scripts\python.exe.
environments/studio/bin/python scripts/automation/n8n_integration.py configure-runtime --auto
environments/studio/bin/python scripts/automation/native_services.py start n8n-owned
environments/studio/bin/python scripts/automation/n8n_integration.py status-owned
environments/studio/bin/python scripts/automation/native_services.py stop n8n-owned
```

Enrollment only locates and hashes existing runtime files. If automatic discovery
cannot locate a custom npm layout, provide `configure-runtime --package <n8n-package-directory>
--node <node-executable>` explicitly. A changed runtime requires renewed enrollment.
The package directory must contain n8n's package metadata, entry and license.
Runtime version compatibility still belongs to that independently installed n8n
release; Studio does not silently update Node.js or n8n.

The isolated profile is `state/n8n-owned` inside the chosen Studio installation.
Windows launches through an independent WMI bootstrap; macOS/Linux launch a separate
process session. Both retain fixed loopback ports, executable/start-time identity
checks, and graceful idle-only shutdown.

## Using the Studio panel

Open **Models and Automations → Automations**. This child dropdown contains the
n8n panel and guides you through three steps:

1. **Choose an instance.** The Studio instance has a separate local profile at
   `127.0.0.1:5680`. Its badge distinguishes not configured, stopped, starting,
   ready and needs attention. Start/stop controls apply only to this profile;
   stop is enabled only with verified idle control. Open the editor to complete
   n8n's normal first-use account setup. **Your existing n8n** accepts a base
   address and checks it only when you click. Studio does not start/stop or read
   that existing profile. Opening the panel checks only the owned instance;
   while both dropdowns are open and the page visible, its read-only status
   refreshes every 20 seconds. Closing either fold or hiding the page clears the API key,
   aborts pending UI requests and ignores stale replies; this does not cancel
   an already accepted runtime action or workflow import.
2. **Prepare a workflow.** **Blank text starter** leaves its prompt empty for
   editing in n8n. **Current Studio task settings** copies the actual current
   prompt, model IDs, tuning and pipeline stage selections at download/import
   time without queuing a task or altering your draft. The panel shows a summary
   and folded JSON preview. Required fields must be complete. Uploaded or
   restored attachments, required-file tasks and resume files cannot be silently
   omitted: this handoff is blocked and explains how to use a blank starter.
   Browser files/save-folder grants are not portable n8n inputs. Advanced
   file-based automations need persistent, API-compatible inputs configured in
   the n8n workflow.
3. **Add it to n8n.** Download the JSON, create a new n8n workflow and use its
   workflow menu (…) → **Import from File**. Review **Studio settings**, fill any
   missing input and execute manually. This is the primary route and needs no
   n8n API key. Optional **Import directly with an API key** creates one new
   inactive workflow in the selected instance and offers a link to it. It never
   runs it, replaces a workflow or activates one automatically.

For the API shortcut, create a key in n8n **Settings → n8n API → Create an API
key**. If scopes are available, workflow creation and listing are needed for the
shortcut plus its verification check. A verified key means the list request
succeeded; creation permission is checked by the actual create request. Keys are
not saved, logged, included in downloads or browser storage, and are cleared on
import completion/failure, instance/address change, API-fold close or panel
collapse. Verification may retain the key transiently in the password field so
you can perform the requested import without pasting it twice.

If a create request loses its reply or returns an unverifiable result, Studio
reports that its outcome is unknown. The workflow may already exist: check the
selected n8n editor before importing again. Studio does not retry the create
request automatically or claim success without a valid workflow ID and state.

A successful health check says the selected n8n is reachable. It does not prove
that n8n can reach Studio, that an API key is valid, that it can create workflows,
or that a model can run. These states are shown separately, and readable errors
avoid raw external responses or PowerShell output. Refresh status after a lost
start/stop response rather than repeating it blindly. Manual download remains
available when the optional owned runtime is absent.

The workflow's final node returns result JSON and available artifact URLs, not
an automatic binary-file download or a native save-folder interaction. Results
also appear in Studio's queue; use **Save results** there to choose a folder.
Relative artifact URLs are resolved against the Studio address. The help fold
explains the 65-minute workflow bound, queue/RAM waits, cancellation and the
unconfigured n8n Python Code runner. No model/GPU guards or workflow execution
semantics change with this UI update.

## External instance

For native n8n on the same computer, import
`workflows/n8n/local-ai-pluggable-task.json` from the installation. It is inactive, has no workflow
ID or credentials, and does not replace an existing workflow. In **Studio
settings**, select `kind` and the complete `input` object from Studio's `/models`
contracts or `/model-catalog`. Model selection and supported generation settings
belong in `input`; the template forwards them without interpretation. Blank input
is intentional and must be completed before execution.

The template submits `/jobs`, waits, polls the accepted job ID, handles terminal
failures, and reads the result. It has a 65-minute execution bound. Stopping n8n
execution does not cancel an accepted Studio job: cancel that ID in Studio or
POST `/jobs/{id}/cancel` with `{}`. No automatic retry or public posting occurs.
Programmatic media jobs retain ordinary working outputs under the project;
the native save-folder dialog remains a user interaction in Studio.

All four checked-in examples are now generated from the same queued connector
in `scripts/setup/build-n8n-workflows.py`. Their filenames remain compatible:

- `local-ai-pluggable-task.json` and `local-queued-task.json` are blank text
  starters. Set `kind` and `input` in **Studio settings** before running.
- `local-content-studio.json` is a complete video starter with a blank topic.
- `local-text-speech-transcription.json` queues text, then speech, then
  transcription. Fill the prompt in **Text: Studio settings**. Each stage polls
  its own job and passes the real result to the next stage. The generated audio
  path comes from the speech result; no fixed input directory is needed.

The former direct Ollama/speech example has been replaced: no shipped workflow
bypasses Studio's FIFO, cancellation, RAM guards or GPU coordination. Examples
are inactive, contain no credentials, and make no inference calls until a user
imports, configures and runs them. The revised three-stage example has software
expression/branch checks; a new live model run was deliberately not performed.

Optional API import uses a key that **you create in n8n**. This connector never
reads the existing n8n database, profile config, encryption key or credentials:

```powershell
# Set C_AI_N8N_API_KEY in this shell without putting it in source or shell history.
.\environments\studio\Scripts\python.exe scripts/automation/n8n_integration.py status --url http://127.0.0.1:5678
.\environments\studio\Scripts\python.exe scripts/automation/n8n_integration.py import-template --url http://127.0.0.1:5678
```

Import makes one new inactive workflow through the authenticated public API; it
does not activate, update or delete other workflows. API redirects are refused
so a key cannot silently follow a redirect. The response exposes only the new
workflow's ID/name/active flag, not existing workflow content or the key.

## Project-owned local add-on

```powershell
.\environments\studio\Scripts\python.exe scripts/automation/native_services.py start n8n-owned
.\environments\studio\Scripts\python.exe scripts/automation/n8n_integration.py status-owned
.\environments\studio\Scripts\python.exe scripts/automation/native_services.py stop n8n-owned
```

The editor is at <http://127.0.0.1:5680>. Complete n8n's normal owner-account setup
there yourself; Studio does not invent an account, reset authentication or read
your password. The task broker uses loopback 5681. Authenticated local control
uses 5682 with a random private token under the ignored project state folder.
The controller exposes only process health, active execution count and graceful
idle shutdown; its token is never returned by Studio capability/status metadata.

This instance has its own user folder and SQLite database under
`state/n8n-owned`. Inherited n8n/database/license/proxy configuration is
discarded. It reuses the installed native Node/n8n runtime read-only; it does not
copy your existing n8n profile, workflows or credentials. Diagnostics, version
notifications, remote templates and automatic license renewal are disabled for
this isolated instance. Existing n8n at 5678 is untouched. The isolated profile uses the JavaScript runner; Python Code nodes are disabled because no separate n8n Python runner is configured. Studio model inference still uses its own isolated Python workers through HTTP.

The process runs independently of Studio’s browser tab. Start checks ports, the 75 GiB disk reserve and 2 GiB free RAM.
First startup can be slow while a large npm dependency tree is loaded and the
new database is initialized. Stop verifies executable/PID/start time/listener,
refuses active owned executions and calls n8n's own graceful termination handler.
It does not force-kill n8n, stop the external instance, or change autostart.

The runtime enrollment file records Node, n8n entry/package/license SHA256 and
version. If your separately installed runtime changes, review and enroll it again:

```powershell
.\environments\studio\Scripts\python.exe scripts/automation/n8n_integration.py configure-runtime --package "$env:APPDATA\npm\node_modules\n8n" --node 'C:\Program Files\nodejs\node.exe'
```

## Remote and container instances

`127.0.0.1` in n8n Cloud, another computer, Docker or WSL refers to that execution
environment, not this Studio host. A successful Cloud API connection does not
make Studio's local models reachable from Cloud. HTTPS remote API access is an
explicit CLI option (`--allow-remote`), but this integration creates no tunnel,
public listener, firewall rule or unauthenticated remote bridge. Such networking
requires a separate approved authentication/reachability design.

## License and packaging

The optional runtime is n8n 2.43.5 under its own **Sustainable Use License 1.0** and
third-party notices. The license permits personal/internal business use; free
non-commercial distribution is subject to its conditions. It does not grant an
unrestricted right to redistribute n8n inside a paid/commercial product. Exposing
the n8n editor as part of another product can require an OEM agreement. Studio packages include connector source and workflow templates,
**not n8n itself**, credentials, databases, a commercial license, or a claim that
n8n is MIT/Apache software. Users provide their own separately licensed runtime.

Official references checked 23 October 2026:

- [License](https://github.com/n8n-io/n8n/blob/master/LICENSE.md)
- [OEM/editor integration](https://docs.n8n.io/embed/)
- [npm installation and Node compatibility](https://docs.n8n.io/hosting/installation/npm/)
- [API authentication](https://docs.n8n.io/api/authentication/)
- [Server CLI import/export](https://docs.n8n.io/deploy/host-n8n/configure-n8n/use-the-command-line.md)
- [Deployment variables](https://docs.n8n.io/deploy/host-n8n/configure-n8n/basic-configuration/use-environment-variables/deployment.md)

The tested n8n 2.43.5 package specifies Node >=24.0.0. No global npm installation, update, paid activation or
runtime download is performed by these scripts.
