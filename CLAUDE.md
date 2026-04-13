# Ad Trafficking Agent - Claude Code Project Context

## Project Overview
Automated ad trafficking system on Google Cloud Platform. Monitors Gmail for insertion order emails, validates against Boostr OMS, generates trafficking sheets, and updates Google Ad Manager (GAM) with zero manual intervention.

## Architecture
- **Pattern**: Planner-Executor with human-in-the-loop approval
- **Orchestration**: Vertex AI Reasoning Engine (Sequential Agent)
- **Event-driven**: Gmail Watch -> Pub/Sub -> Cloud Function -> Agent
- **State**: Stateless Cloud Functions with GCS persistence (metadata.json + sheet.xlsx)

## Key Components
- `adk_sequential_agent.py` - Main agent orchestrator (Tools A-D)
- `src/services/email_service.py` - Gmail API integration (OAuth + Service Account)
- `src/services/boostr_service.py` - Boostr OMS REST API validation
- `src/services/gam_service.py` - Google Ad Manager SOAP API (v202502)
- `src/services/sheet_service.py` - Trafficking sheet generator (Python + Gemini fallback)
- `src/utils/secret_manager.py` - GCP Secret Manager client
- `cloud_function/main.py` - Pub/Sub trigger handler

## Workflow
1. Tool A: Email Monitor - download attachments, extract Operative ID & Campaign Name
2. Tool B: Boostr Lookup - validate campaign exists, budget > $0, active status
3. Tool C: Sheet Generator - create standardized trafficking sheet, upload to GCS
4. [APPROVAL EMAIL] - human reviews and replies "APPROVED"
5. Tool D: GAM Updater - create orders/line items/creatives in Google Ad Manager

## Email Subject Rules
- `IO_TAGS` = skip OMS + GAM validation, can CREATE new orders
- `IO_TAGS_FILE` = full validation required, update-only mode

## Tech Stack
- Python 3.13+, Vertex AI, Cloud Functions, Pub/Sub, Cloud Storage
- Gmail API, Boostr REST API, GAM SOAP API (v202502)
- pandas, openpyxl for sheet processing
- Google Secret Manager for credentials

## Naming Conventions
- GAM Order name: `{Advertiser}_{Campaign}_{OperativeID}` (skip Advertiser if missing)
- GCS path: `sheets/{operative_id}/Trafficking_Sheet_{operative_id}.xlsx`
- Services follow `{name}_service.py` pattern in `src/services/`

## Important Rules
- ALWAYS use advertiser name from the trafficking sheet file, not from Boostr
- Campaign name matching is EXACT (case-insensitive) against Boostr OMS
- Mark emails as read immediately after processing (idempotency)
- All temp files must be cleaned up; persist via GCS only
- Cloud Functions are stateless - use GCS metadata.json for state transfer

## Environment
- GCP Project: beckett-app
- Region: us-central1
- GCS Bucket: beckett-app-trafficking-sheets
- Gmail: insertionorderbox@gmail.com
- GAM Network Code: 6551281

## Testing
- Use test IOs: 911153 (Delta), 911152 (Golden Corral), 911151 (GAM Test)
- Test scripts in root: `test_e2e_workflow.py`, `test_agent_demo.py`, etc.
- Always test planner mode before executor mode
- Use `send_test_email.py` to simulate inbound IOs

## Build & Deploy
```bash
# Deploy agent to Vertex AI
python deploy_agent.py

# Set up Gmail watch
python setup_gmail_watch.py

# Set up Cloud Function trigger
python setup_auto_trigger.py

# Run e2e test
python test_e2e_workflow.py
```
