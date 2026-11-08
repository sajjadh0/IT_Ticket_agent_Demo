# RB-03: Disk Space — cleanup procedure on storage nodes

## Trigger
The user reports low disk space warnings or a node running out of storage.

## Gatekeeping
Cleanup applies only to storage nodes. The default retention threshold is
10 GB of free space, unless the user explicitly specifies a different one.

## Procedure
1. Identify the target node. Allowed nodes: storage-node-1.
2. Call `diagnose(targets=<node>)` to confirm the node is reachable and check
   its load and log highlights.
3. Propose the cleanup: `clear_disk_space(node=<node>, threshold_gb=<10>)`
   and wait for approval.
4. Report the amount of space freed (from the tool result) and the threshold
   used.

## Rules
- Never clear disk space on a node that is not registered or not reachable.
- Always mention the threshold in the final report.
- If the diagnose result shows the node is CRITICAL, report that and stop —
  cleanup decisions on an unhealthy node belong to the on-call engineer.

## Tools used
diagnose (read-only), clear_disk_space (risky — needs approval)
