# RB-04: Latency & SLA — investigating degraded performance

## Trigger
A service responds but is slow: the user says it feels slow, a health check
via RB-01 returned DEGRADED, or diagnostics show high latency.

## Procedure
1. Call `diagnose(targets=<name>)` and compare the p95 latency against our
   SLA limit of 500 ms.
2. If p95 exceeds the SLA limit, use the recent log highlights in the same
   result to find the most frequent error signature.
3. Report a compact summary: current p95, the SLA limit, the top error
   signature found, and the recommended next procedure (e.g. RB-02 if a
   crash loop or OOM signature is visible in the logs).
4. If logs show slow queries or possible pool exhaustion, recommend checking
   query patterns and pool utilization before changing indexes or pool
   settings. These are investigation suggestions, not confirmed fixes.

## Rules
- Do not restart a service for latency alone. Restarts follow RB-02 and only
  when the documented symptoms (crash loop, OOM kill, probe failures) appear.
- Always state the measured p95 and the SLA limit side by side.
- Treat 500 ms as the SLA threshold: a p95 below 500 ms is not an SLA breach,
  even if it is higher than a separate health-check reading.
- Describe log signatures as evidence or symptoms, not as a confirmed root
  cause. Recommend investigation without implying an unverified fix is needed.

## Tools used
diagnose (read-only)
