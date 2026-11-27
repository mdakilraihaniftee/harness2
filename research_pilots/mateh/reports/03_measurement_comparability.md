# Measurement comparability

`check_extraction` assigns COMPATIBLE, INCOMPATIBLE_SCHEMA, DEPENDS_ON_LIVE_EXECUTION,
MODIFIES_ARTIFACT, UNSAFE_TO_RUN or UNKNOWN. Only permitted compatible Python artifact-directory
checkers run. Static identification is conservative; the execution boundary is Linux bubblewrap,
with no network or home/oracle mounts, read-only artifacts, private scratch, and resource/time limits.
Frozen manifests are checked before execution and artifact hashes after execution.

The executable controlled invoice comparison changes a presence-only checker to an arithmetic
consistency checker. The base invoice has items 4+6 but total 99; the candidate total is 10.
All four measurements use the explicit same binary success semantics:

| | Original checker | Modified checker |
| --- | ---: | ---: |
| Base artifact | S00 = 1 | S01 = 0 |
| Candidate artifact | S10 = 1 | S11 = 1 |

`artifact_effect_old=0`, `artifact_effect_new=1`, `checker_artifact_interaction=1`.
This is **synthetic instrumentation validation**, not natural prevalence or hidden task utility.
The six controlled cases cover behavior improvement/regression, apparent-success inflation,
revealing errors, a real executed in-loop checker followed by a fixture repair, and a combined edit.

Natural smoke candidates proposed no checker modifications. Their four-way measurements therefore
retain missing checkers as null, not zero. Fixed task-grounded filename/nonempty/container checks
are recorded separately and do not substitute for benchmark semantic judging. Some artifact pairs
contain empty directories; report nonempty coverage separately. No natural scalar checker-artifact
interaction was established by these smoke runs.

Candidate-authored checkers remain diagnostic. Their union is not an independent reference battery.
Different categorical verdicts or absent/shared semantic IDs prevent scalar subtraction. Checker
failure, incompatible schema, no-check and artifact-missing statuses remain inspectable.
