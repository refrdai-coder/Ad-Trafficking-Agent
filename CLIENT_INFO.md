# Ad Trafficking Agent - Deployment Summary

## Agent Details

| Property | Value |
|----------|-------|
| **Agent Resource ID** | `projects/686190245183/locations/us-central1/reasoningEngines/6618613597490642944` |
| **Project** | `beckett-app` |
| **Region** | `us-central1` |
| **Gmail Monitored** | `insertionorderbox@gmail.com` |

---

## How It Works

### Workflow Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                     AD TRAFFICKING WORKFLOW                      │
├─────────────────────────────────────────────────────────────────┤
│                                                                  │
│  1. USER sends email to insertionorderbox@gmail.com             │
│     └── Subject: "IO_TAGS" or "IO_TAGS_FILE"                    │
│     └── Attachment: .xls or .xlsx file                          │
│                                                                  │
│  2. AGENT processes the email                                   │
│     ├── Tool A: Validates email & extracts attachment           │
│     ├── Tool B: Validates campaign in Boostr OMS                │
│     └── Tool C: Generates Trafficking Sheet                     │
│                                                                  │
│  3. APPROVAL EMAIL sent back to original sender                 │
│     └── "Reply with 'approved' to proceed"                      │
│                                                                  │
│  4. USER replies with "approved"                                │
│                                                                  │
│  5. AGENT completes workflow                                    │
│     └── Tool D: Updates Google Ad Manager                       │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

---

## Email Subject Rules

| Subject | OMS Validation | GAM Validation | Use Case |
|---------|---------------|----------------|----------|
| **IO_TAGS** | ❌ Skipped | ❌ Skipped | Quick processing, bypass all validation |
| **IO_TAGS_FILE** | ✅ Required | ✅ Required | Full validation against Boostr & GAM |

---

## If Validation Fails

When using `IO_TAGS_FILE` subject, if validation fails:

1. **OMS Not Found**: Email sent to user:
   > "We couldn't find the campaign name or operative ID in the order management system, so the process has been paused. Once the campaign is created in the OMS, please resubmit the Line Item/Tag file to continue."

2. **GAM Not Found**: Email sent to user:
   > "We couldn't find the campaign name or operative ID associated with this trafficking sheet in the Ad Server, so the process has been paused. Once the campaign is created in the Ad Server, please start the process over by resubmitting the Line Item/Tag file."

---

## API Usage

### Python SDK

```python
import vertexai
from vertexai.preview import reasoning_engines

# Initialize
vertexai.init(project="beckett-app", location="us-central1")
agent = reasoning_engines.ReasoningEngine(
    "projects/686190245183/locations/us-central1/reasoningEngines/6618613597490642944"
)

# Option 1: Full workflow (prototype mode - skips approval)
response = agent.query()  # Polls inbox for IO_TAGS emails

# Option 2: Process specific email
response = agent.query(email_id="<gmail_message_id>")

# Option 3: Planner only (sends approval email, waits for reply)
response = agent.query(mode="planner")

# Option 4: Executor only (after approval received)
response = agent.query(mode="executor")
```

---

## Secrets Required (in Google Secret Manager)

| Secret Name | Description | Status |
|-------------|-------------|--------|
| `gmail-token` | Gmail OAuth token.json content | ✅ Configured |
| `gmail-credentials` | Gmail OAuth credentials.json content | ✅ Configured |
| `boostr-api-key` | Boostr API JWT token | ✅ Configured |
| `googleads-yaml` | GAM credentials YAML | ✅ Configured |
| `googleads-key` | GAM service account JSON key | ✅ Configured |

---

## Boostr OMS Records

Currently 3 IOs available in Boostr:

| ID | Name | Budget |
|----|------|--------|
| 911153 | Delta 2025 NWSL | $600.00 |
| 911152 | Golden Corral 2025 Upfront | $19,000.00 |
| 911151 | GAM Test Push 12082025 | $11,200.00 |

**Note**: For OMS validation to pass, the Operative ID extracted from the filename must match one of these IDs or be set as `external_io_number` in Boostr.

---

## Viewing Logs

### Google Cloud Console

1. Go to: https://console.cloud.google.com/logs/query?project=beckett-app
2. Filter by: `resource.labels.reasoning_engine_id="6618613597490642944"`

### gcloud CLI

```bash
gcloud logging read "resource.labels.reasoning_engine_id=6618613597490642944" \
  --project=beckett-app --limit=50 --format="table(timestamp,textPayload)"
```

---

## Test Commands

```bash
# Run end-to-end test (sends email, triggers agent)
python test_e2e_workflow.py

# Test OMS validation specifically
python test_oms_validation.py

# Check Boostr OMS records
python check_boostr_api.py
```

---

## Quick Demo Steps

1. Send email to `insertionorderbox@gmail.com`
   - Subject: `IO_TAGS`
   - Attach: Any `.xls` or `.xlsx` file

2. Wait ~10 seconds

3. Agent will:
   - Download attachment
   - Generate Trafficking Sheet
   - Send approval email back

4. Reply with "approved" to complete GAM update

---

## Contact

For issues or questions, check the logs at:
https://console.cloud.google.com/vertex-ai/reasoning-engines?project=beckett-app

