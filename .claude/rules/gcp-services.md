---
paths:
  - "src/services/**"
  - "src/utils/**"
---

# GCP Service Rules

- All GCP credentials must go through Secret Manager (`src/utils/secret_manager.py`)
- Never hardcode project IDs, bucket names, or API keys
- Service classes must handle both local dev (env vars) and cloud (Secret Manager) credential sources
- Gmail service supports dual auth: OAuth 2.0 (user) + Service Account (domain-wide)
- GAM service uses SOAP API v202502 - do not upgrade without testing
- Boostr service uses exact case-insensitive campaign name matching
- All services must use structured logging via `google.cloud.logging`
