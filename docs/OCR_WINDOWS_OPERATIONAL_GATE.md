# Windows OCR operational release gate

**NO-GO for a controlled production rollout.** Windows Task Scheduler launched a temporary probe under the approved operator account. The configured automatic retry did not launch after the probe returned exit code 17. The host also lacked an authorized disposable Supabase and Qdrant stack reachable from Windows.

| Gate | Result | Observation |
| --- | --- | --- |
| Scheduled task launch | PASS | The one-time trigger launched the probe with the qualified Python 3.14.4 virtual environment. The process loaded PyMuPDF 2.2 and ONNX Runtime 1.32.0 and verified the English tessdata and both pinned BGE artifact digests. |
| Scheduled restart | FAIL | The task had one retry scheduled at a 60-second interval. Scheduler recorded the controlled application exit of 17 (`0x11`). A second launch did not occur during the 135-second observation window. The separate Scheduler stop stage was not reached. |
| Windows-to-standalone-service integration | BLOCKED | No approved local container runtime or Windows-reachable isolated stack was available. |
| Scheduled job publication and physical-page retrieval | BLOCKED | No Windows service-backed job was submitted. |
| Job interruption, lease expiry, stale-generation rejection and vector cleanup | BLOCKED | These checks require the scheduled worker to claim a job on the disposable stack. |
| Temporary resource cleanup | PASS | The probe task was unregistered. No probe process remained. The temporary probe scripts and marker files were removed. No service fixtures were created. |

## Existing task inspection

`DocuMind Admitted BGE Worker` is Ready, with an enabled logon trigger for its interactive operator account. The task owner and execution principal match the approved operator. It uses limited run level, permits on-demand start and has zero Scheduler retries. The Python 3.14.4 executable, launcher and working directory exist. The launcher references `app.ingestion_worker`. The task status, last execution result, retry count and file write timestamp matched before and after qualification.

Scheduler’s `0x41303` means the task has never run. The current Explorer session began on 9 December at 14:44:01 IST. The task file was created at 21:29:51 IST, about six hours and 46 minutes later. The timing supports a missed initial logon as the most likely cause. This is a logon trigger, and `StartWhenAvailable` applies to eligible time-based triggers. Task Scheduler Operational history was disabled, and the Security log was unavailable to the operator. The timestamps alone cannot establish the complete logon history. [Windows result codes](https://learn.microsoft.com/en-us/windows/win32/taskschd/task-scheduler-error-and-success-constants) · [Logon trigger](https://learn.microsoft.com/en-us/windows/win32/api/taskschd/nn-taskschd-ilogontrigger) · [StartWhenAvailable](https://learn.microsoft.com/en-us/windows/win32/taskschd/tasksettings-startwhenavailable)

The retry result applies to a successful process launch followed by a nonzero application exit on this host. The task schema supports retry count and interval, and the Windows protocol describes retrying unmet start conditions or an action that fails to start. The next qualification needs to demonstrate recovery from an actual worker exit. [Restart settings](https://learn.microsoft.com/en-us/windows/win32/taskschd/taskschedulerschema-restartonfailure-settingstype-element) · [Windows Task Scheduler protocol](https://winprotocoldoc.z19.web.core.windows.net/MS-TSCH/%5BMS-TSCH%5D-131114.pdf)

## Minimum owner prerequisite

Make an approved, disposable Docker-enabled Linux host available over private SSH with container-start permission. The host can use existing hardware. Keep service inbound access restricted to the host and the approved SSH path. This is the only infrastructure prerequisite needed from the owner. The repository has the pinned stack recipe for Supabase CLI 2.118.0 and Qdrant 1.19.0. Connect the Windows operator session to the isolated Supabase API on localhost port 47521 and Qdrant on localhost port 6333 through SSH local forwarding. Keep disposable Supabase credentials in an operator-only local configuration. [Isolated stack recipe](../.github/workflows/local-ocr-lab.yml)

```powershell
ssh -o ExitOnForwardFailure=yes -N -L 127.0.0.1:47521:127.0.0.1:47521 -L 127.0.0.1:6333:127.0.0.1:6333 <approved-host-alias>
```

The Windows host had no available Docker runtime or WSL distribution. Its tested loopback ports had no listeners. GitHub’s private Codespaces forwarding was investigated, but the current session returned HTTP 403 and lacked the `codespace` scope. No paid or public service was provisioned. [Codespaces private port security](https://docs.github.com/en/codespaces/reference/security-in-github-codespaces)

With the endpoints available, reuse the standalone harness’s fixtures and assertions and let the temporary Windows task start, interrupt and restart the worker. Verify a reclaimed attempt can publish while the stale generation stays rejected. Then verify the physical-page citation and both Storage and vector deletion. The Linux integration and OCR benchmarks were retained as prior evidence. [Harness](../apps/api/benchmarks/ocr_service_qualification.py) · [Prior qualification](OCR_BENCHMARK_V2.md)

Tested repository revision `bf31a673273fee399ace3fdb587cf7c3eac73d9c`. Additional cost was ₹0. Production rollout and hosted synthetic acceptance require separate authorization. [Sanitized machine evidence](evidence/ocr-ops/windows-operational-gate.json)
