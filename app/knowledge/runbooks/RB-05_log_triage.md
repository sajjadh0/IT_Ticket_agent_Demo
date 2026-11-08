# RB-05: Log Triage — investigating reported errors

## Trigger
The user reports errors or exceptions in a service, or an earlier step of
another runbook (RB-01, RB-02, RB-04) pointed at the logs.

## Procedure
1. Identify the affected service. The default is the service named in the
   user's message; if none is named, ask for it before diagnosing.
2. Call `diagnose(targets=<name>)` and read the `recent_errors` highlights in
   the result.
3. Summarize the logs: the distinct error types found and the most frequent
   error. If the signature matches a crash loop or OOM kill, apply RB-02
   (Service Down) as the next step.

## Rules
- Never invent log content — summarize only what the tool returned.
- A diagnostic read is read-only, but like every action it still waits for
  human approval before it runs.

## Tools used
diagnose (read-only)
