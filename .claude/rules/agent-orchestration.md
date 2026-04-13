---
paths:
  - "adk_sequential_agent.py"
  - "cloud_function/**"
---

# Agent Orchestration Rules

- WorkflowContext is the single source of truth for shared state between tools
- Tools A-D must execute sequentially - never parallelize
- Always check `skip_oms_validation` and `skip_gam_validation` flags before validation steps
- Cloud Function must mark emails as read BEFORE processing (idempotency)
- Planner saves to GCS, Executor retrieves from GCS - no direct state passing
- Status transitions: PENDING -> RUNNING -> AWAITING_APPROVAL -> COMPLETED/FAILED
- Error handling: log error to workflow context, set status FAILED, send failure email
- Never modify the approval email detection logic without full e2e testing
