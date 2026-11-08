# RB-01: Service Health Check — how we respond to a health-check request

## Trigger
A user reports a service is slow, unresponsive, or explicitly asks for a
health check. Examples: "check the health of payments-api", "is auth-service up?"

## Gatekeeping
The service must exist in the IntelligenzIT services registry. If the service
name is not registered, reject the request and refer the user to the registry.

## Procedure
1. Call `diagnose(targets=<name>)` and wait for the result.
2. Act on the result exactly as described below:
   - HEALTHY: report the status and latency to the user. Procedure complete.
   - DEGRADED: go to step 3 to gather details.
   - CRITICAL: go to step 4 to escalate.
3. DEGRADED: the diagnose result already carries latency, traffic, error rate
   and log highlights. Cross-check the p95 against the RB-04 SLA (500 ms) and
   apply RB-04 (Latency & SLA) if the readings confirm a regression.
4. CRITICAL: apply RB-02 (Service Down). A restart is RB-02's decision, never
   something you coincide with during a plain health check.

## Whole-fleet overview
When the user asks about several services or the whole fleet ("how are all
services doing"), call `diagnose(targets=all)` once. Summarize the result in
a short conversational reply; do not paste the raw diagnostic output.

- If any service is CRITICAL and RB-02 applies, continue to RB-02 and propose
  the first restart as an approval-gated action. Do not finish with a
  recommendations-only list.
- Handle one action at a time and re-diagnose after each approved restart.
- If `storage-node-1` is CRITICAL, follow RB-03's stop condition: do not
  propose cleanup and tell the user to escalate to the on-call engineer.
- If no action is needed, briefly report the statuses and the next step, if
  any.

## Rules
- `diagnose` is read-only and is always the FIRST action of this procedure.
- Never restart a service as part of a plain health check. Restarts belong to RB-02.
- Always echo the health status you received, verbatim, in the report to the user.

## Tools used
diagnose (read-only)
