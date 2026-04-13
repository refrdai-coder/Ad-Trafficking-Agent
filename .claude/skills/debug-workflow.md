---
name: debug-workflow
description: "Debug ad trafficking workflow failures - trace through Tools A-D"
---

# Debug Workflow Skill

When a trafficking job fails:

1. **Identify the failing tool**: Check workflow status (PENDING/RUNNING/AWAITING_APPROVAL/FAILED)
2. **Tool A (Email)**: Check Gmail inbox, verify email format, check attachment parsing
3. **Tool B (OMS)**: Verify campaign exists in Boostr, check exact name match, verify budget > $0
4. **Tool C (Sheet)**: Check GCS for generated sheet, verify column mapping, check row count
5. **Tool D (GAM)**: Check GAM API connection, verify order creation, check creative upload
6. **Check logs**: `gcloud logging read "resource.labels.reasoning_engine_id=6618613597490642944" --project=beckett-app --limit=20`
7. **Check GCS artifacts**: Look for `sheets/{operative_id}/metadata.json`
8. **Test fix**: Run `python test_agent_demo.py` before redeploying
