# RB-02: Service Down — restart protocol

## Trigger
A service is reported down or unreachable, or a health check via RB-01
returned CRITICAL.

## Gatekeeping
Restarting a production service is a risky action. It must be proposed as its
own step and approved by the human before it runs.

## Procedure
1. If the conversation has not yet confirmed the outage, first call
   `diagnose(targets=<name>)` to confirm before acting. The result carries the
   status plus recent log highlights (e.g. OOM kill, crash loop) so the report
   can say why the service went down.
2. Propose the restart: `restart_service(service=<name>)` and wait for
   approval. The proposal must state the findings, the diagnosis, and why a
   restart resolves it.
3. After the restart, call `diagnose(targets=<name>)` again and report the
   final status to the user.

## Rules
- Never call `restart_service` twice in one conversation unless the second
  diagnose came back CRITICAL again.
- Always include the log evidence and the before/after health status in the
  final report.

## Tools used
diagnose (read-only), restart_service (risky — needs approval)
