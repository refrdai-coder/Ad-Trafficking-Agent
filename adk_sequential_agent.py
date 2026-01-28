"""
===============================================================================
AD TRAFFICKING WORKFLOW - VERTEX AI ADK SEQUENTIAL AGENT
===============================================================================

Architecture based on Andre's specification (Dec 8, 2025):

PLANNER AGENT (Tools A, B, C):
    Tool A: Email Monitor - Watch inbox, validate attachments
    Tool B: Record Lookup - Verify campaign in Boostr OMS
    Tool C: Generate Sheet - Create trafficking sheet from line mapping/tags

[HUMAN-IN-THE-LOOP APPROVAL STEP]

EXECUTOR AGENT (Tool D):
    Tool D: Update GAM - Push trafficking sheet data to Google Ad Manager

Production Flow:
    Email → Gmail Watch API → Pub/Sub → Cloud Function → Planner Agent
    Approval Email → Gmail Watch API → Pub/Sub → Cloud Function → Executor Agent

For Prototype:
    - Skip human approval step
    - Run Tools A → B → C → D sequentially
    - Display generated trafficking sheet as key output

Deployment Target: Vertex AI Agent Engine
"""

import logging
import os

# =============================================================================
# CLOUD LOGGING SETUP - Captures ALL logs from ALL files in GCP Logs Explorer
# =============================================================================
try:
    import google.cloud.logging
    client = google.cloud.logging.Client()
    client.setup_logging()  # Attaches Cloud Logging handler to root logger
except Exception as e:
    # Fallback for local development
    logging.basicConfig(level=logging.INFO)
    logging.warning(f"Cloud Logging not available: {e}")

from typing import Dict, List, Any, Optional
from dataclasses import dataclass
from enum import Enum
import re

# Google ADK imports (Removed - native implementation)
ADK_AVAILABLE = False

logger = logging.getLogger(__name__)

OMS_NOT_FOUND_MESSAGE = (
    "We couldn’t find the campaign name or operative ID in the order management system, so the process has been paused. "
    "Once the campaign is created in the OMS, please resubmit the Line Item/Tag file to continue."
)

GAM_NOT_FOUND_MESSAGE = (
    "We couldn’t find the campaign name or operative ID associated with this trafficking sheet in the Ad Server, so the process has been paused. "
    "Once the campaign is created in the Ad Server, please start the process over by resubmitting the Line Item/Tag file."
)


def _extract_email_address(from_header: Optional[str]) -> Optional[str]:
    """Extract email from a From header like 'Name <email@domain.com>'."""
    if not from_header:
        return None
    match = re.search(r'[\w\.-]+@[\w\.-]+\.\w+', from_header)
    return match.group(0) if match else None


def _notify_io_sender(context: "WorkflowContext", subject: str, body: str) -> bool:
    """
    Best-effort: send an email back to the original I/O sender.
    Returns True if sent, False otherwise.
    """
    try:
        from src.services.email_service import EmailService
        email_service = EmailService({})
        if not email_service.is_connected():
            context.log("NOTIFY", "Gmail not connected; cannot send notification email")
            return False

        to_addr = context.io_sender_email or _extract_email_address(context.io_sender_raw)
        if not to_addr:
            context.log("NOTIFY", "No sender email found; cannot send notification email")
            return False

        result = email_service.send_email(to=to_addr, subject=subject, body=body)
        ok = bool(result.get("success"))
        context.log("NOTIFY", f"Notification send result: success={ok}", metadata={"to": to_addr})
        return ok
    except Exception as e:
        context.log("NOTIFY", f"Notification send failed: {e}")
        return False


# =============================================================================
# GCS HELPERS - For persisting trafficking sheets across requests
# =============================================================================

GCS_BUCKET = os.getenv("GCS_BUCKET", "beckett-app-trafficking-sheets")


def _upload_sheet_to_gcs(local_path: str, operative_id: str, context: "WorkflowContext") -> Optional[str]:
    """Upload trafficking sheet to GCS for persistence."""
    try:
        from google.cloud import storage
        
        client = storage.Client()
        bucket = client.bucket(GCS_BUCKET)
        
        blob_name = f"sheets/{operative_id}/Trafficking_Sheet_{operative_id}.xlsx"
        blob = bucket.blob(blob_name)
        blob.upload_from_filename(local_path)
        
        gcs_path = f"gs://{GCS_BUCKET}/{blob_name}"
        context.log("TOOL_C", f"Uploaded sheet to GCS: {gcs_path}")
        return gcs_path
        
    except Exception as e:
        # Non-fatal - sheet is still available locally
        context.log("TOOL_C", f"GCS upload failed (non-fatal): {e}")
        return None


def _download_sheet_from_gcs(operative_id: str) -> Optional[str]:
    """Download trafficking sheet from GCS to temp location."""
    try:
        import tempfile
        from google.cloud import storage
        
        client = storage.Client()
        bucket = client.bucket(GCS_BUCKET)
        
        blob_name = f"sheets/{operative_id}/Trafficking_Sheet_{operative_id}.xlsx"
        blob = bucket.blob(blob_name)
        
        if not blob.exists():
            logger.warning(f"Sheet not found in GCS: {blob_name}")
            return None
        
        local_path = tempfile.mktemp(suffix=".xlsx", prefix=f"trafficking_{operative_id}_")
        blob.download_to_filename(local_path)
        logger.info(f"Downloaded sheet from GCS: {blob_name} -> {local_path}")
        return local_path
        
    except Exception as e:
        logger.exception(f"GCS download failed: {e}")
        return None


def _save_metadata_to_gcs(operative_id: str, metadata: Dict[str, Any]) -> bool:
    """Save workflow metadata (sender email, etc.) to GCS."""
    try:
        import json
        from google.cloud import storage
        
        client = storage.Client()
        bucket = client.bucket(GCS_BUCKET)
        
        blob_name = f"sheets/{operative_id}/metadata.json"
        blob = bucket.blob(blob_name)
        blob.upload_from_string(json.dumps(metadata), content_type='application/json')
        
        logger.info(f"Saved metadata to GCS: {blob_name}")
        return True
        
    except Exception as e:
        logger.exception(f"Failed to save metadata to GCS: {e}")
        return False


def _load_metadata_from_gcs(operative_id: str) -> Optional[Dict[str, Any]]:
    """Load workflow metadata from GCS."""
    try:
        import json
        from google.cloud import storage
        
        client = storage.Client()
        bucket = client.bucket(GCS_BUCKET)
        
        blob_name = f"sheets/{operative_id}/metadata.json"
        blob = bucket.blob(blob_name)
        
        if not blob.exists():
            logger.warning(f"Metadata not found in GCS: {blob_name}")
            return None
        
        data = blob.download_as_string()
        metadata = json.loads(data)
        logger.info(f"Loaded metadata from GCS: {blob_name}")
        return metadata
        
    except Exception as e:
        logger.error(f"GCS download failed: {e}")
        return None


class WorkflowStatus(Enum):
    """Workflow execution status."""
    PENDING = "pending"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass
class WorkflowContext:
    """Shared context passed between tools in the workflow."""
    email_id: Optional[str] = None
    io_sender_raw: Optional[str] = None
    io_sender_email: Optional[str] = None
    io_subject: Optional[str] = None
    skip_oms_validation: bool = False
    skip_gam_validation: bool = False
    operative_id: Optional[str] = None
    campaign_name: Optional[str] = None
    advertiser_name: Optional[str] = None  # From sheet file, NOT default/placeholder
    attachments: List[str] = None
    boostr_order: Optional[Dict] = None
    trafficking_sheet_path: Optional[str] = None
    gam_order_id: Optional[str] = None
    status: WorkflowStatus = WorkflowStatus.PENDING
    logs: List[Dict] = None
    errors: List[str] = None
    
    def __post_init__(self):
        if self.attachments is None:
            self.attachments = []
        if self.logs is None:
            self.logs = []
        if self.errors is None:
            self.errors = []
    
    def log(self, step: str, message: str, metadata: Dict = None):
        """Add log entry."""
        from datetime import datetime
        self.logs.append({
            "timestamp": datetime.utcnow().isoformat(),
            "step": step,
            "message": message,
            "metadata": metadata or {}
        })
        logger.info(f"[{step}] {message}")


# =============================================================================
# TOOL A: EMAIL MONITOR
# =============================================================================

def tool_a_email_monitor(context: WorkflowContext, 
                          email_id: str = None,
                          attachment_paths: List[str] = None) -> Dict[str, Any]:
    """
    Tool A: Email Monitor
    
    Functionality:
    - Watches dedicated inbox for emails with .xls/.xlsx attachments
    - Validates email format and attachment presence
    - Extracts line mapping and/or tag files
    - Writes results to log
    
    Args:
        context: Shared workflow context
        email_id: Gmail message ID (if triggered by email)
        attachment_paths: Direct file paths (for manual/testing mode)
    
    Returns:
        Dict with validation results and attachment info
    """
    context.log("TOOL_A", "Starting Email Monitor")
    context.status = WorkflowStatus.RUNNING
    
    result = {
        "success": False,
        "email_id": email_id,
        "attachments": [],
        "operative_id": None,
        "errors": []
    }
    
    try:
        import os  # Import at function scope to be available in all branches
        
        # Mode 1: Direct file paths (for testing/manual trigger)
        if attachment_paths:
            context.log("TOOL_A", f"Processing {len(attachment_paths)} direct file(s)")
            
            for path in attachment_paths:
                if os.path.exists(path):
                    filename = os.path.basename(path)
                    if filename.endswith(('.xls', '.xlsx')):
                        result["attachments"].append({
                            "path": path,
                            "filename": filename,
                            "type": "excel"
                        })
                        context.attachments.append(path)
                    else:
                        result["errors"].append(f"Invalid file type: {filename}")
                else:
                    result["errors"].append(f"File not found: {path}")
            
            if result["attachments"]:
                result["success"] = True
                
                # Extract Operative ID and Campaign Name from filename 
                # Format: "{OperativeID}_{CampaignName}_..." e.g., "215891_Delta2025NWSL_V2_9.10.xlsx"
                for att in result["attachments"]:
                    filename = att["filename"]
                    parts = filename.split("_")
                    if parts and parts[0].isdigit():
                        result["operative_id"] = parts[0]
                        context.operative_id = parts[0]
                        # Extract campaign name (second part of filename)
                        if len(parts) > 1:
                            # Campaign name is parts[1], possibly cleaned up
                            campaign_part = parts[1]
                            # Remove file extension if present
                            campaign_part = re.sub(r'\.(xlsx?|csv)$', '', campaign_part, flags=re.IGNORECASE)
                            result["campaign_name"] = campaign_part
                            context.campaign_name = campaign_part
                            context.log("TOOL_A", f"Extracted Campaign Name from filename: {campaign_part}")
                        break
                    # Fallback: find first 5+ digit sequence anywhere in the filename
                    m = re.search(r"(\d{5,})", filename)
                    if m:
                        result["operative_id"] = m.group(1)
                        context.operative_id = m.group(1)
                        break

                # Fallback: extract Operative ID from file contents (metadata/sheets)
                if not context.operative_id:
                    try:
                        from src.services.sheet_service import TraffickingSheetGenerator
                        gen = TraffickingSheetGenerator()
                        extracted = gen.extract_operative_id(result["attachments"][0]["path"])
                        if extracted:
                            result["operative_id"] = extracted
                            context.operative_id = extracted
                            context.log("TOOL_A", f"Extracted Operative ID from file contents: {extracted}")
                    except Exception as e:
                        context.log("TOOL_A", f"Could not extract Operative ID from file contents: {e}")
                
                # Extract Campaign Name from file contents (overrides filename extraction)
                try:
                    from src.services.sheet_service import TraffickingSheetGenerator
                    gen = TraffickingSheetGenerator()
                    campaign_from_file = gen.extract_campaign_name(result["attachments"][0]["path"])
                    if campaign_from_file:
                        result["campaign_name"] = campaign_from_file
                        context.campaign_name = campaign_from_file
                        context.log("TOOL_A", f"Extracted Campaign Name from file contents: {campaign_from_file}")
                except Exception as e:
                    context.log("TOOL_A", f"Could not extract Campaign Name from file contents: {e}")
                
                # Extract Advertiser from file contents (CLIENT REQUIREMENT: use sheet value, not default!)
                try:
                    from src.services.sheet_service import TraffickingSheetGenerator
                    gen = TraffickingSheetGenerator()
                    advertiser_from_file = gen.extract_advertiser(result["attachments"][0]["path"])
                    if advertiser_from_file:
                        result["advertiser_name"] = advertiser_from_file
                        context.advertiser_name = advertiser_from_file
                        context.log("TOOL_A", f"Extracted Advertiser from file contents: {advertiser_from_file}")
                    else:
                        context.log("TOOL_A", "No Advertiser found in file - will be skipped in order naming")
                except Exception as e:
                    context.log("TOOL_A", f"Could not extract Advertiser from file contents: {e}")
        
        # Mode 2: Gmail API for a specific message id (production / explicit trigger)
        elif email_id:
            context.log("TOOL_A", f"Fetching email: {email_id}")
            
            from src.services.email_service import EmailService
            email_service = EmailService({})
            
            # Validate email
            validation = email_service.validate_io_email(email_id)
            
            if validation["valid"]:
                # Capture original sender + subject for downstream notifications
                context.email_id = email_id
                context.io_subject = validation.get("subject", "")
                context.io_sender_raw = validation.get("from", "")
                context.io_sender_email = _extract_email_address(context.io_sender_raw)

                # Bypass rules (client requirement):
                # - If subject/title is IO_TAGS => skip OMS + GAM validation
                # - If subject/title is IO_TAGS_FILE => do OMS + GAM validation
                subj = (context.io_subject or "").strip().upper()
                if subj == "IO_TAGS":
                    context.skip_oms_validation = True
                    context.skip_gam_validation = True
                    context.log("TOOL_A", "Bypass enabled (IO_TAGS): skipping OMS and GAM validation")
                elif subj == "IO_TAGS_FILE":
                    context.skip_oms_validation = False
                    context.skip_gam_validation = False
                    context.log("TOOL_A", "Validation enabled (IO_TAGS_FILE): OMS and GAM validation will run")

                # Download attachments
                import tempfile
                download_dir = tempfile.mkdtemp(prefix="io_attachments_")
                downloaded = email_service.download_attachments(email_id, download_dir)
                
                for path in downloaded:
                    filename = os.path.basename(path)
                    if filename.endswith(('.xls', '.xlsx')):
                        result["attachments"].append({
                            "path": path,
                            "filename": filename,
                            "type": "excel"
                        })
                        context.attachments.append(path)
                
                if result["attachments"]:
                    result["success"] = True
                    context.email_id = email_id
                    
                    # Extract Operative ID and Campaign Name from filename 
                    # Format: "{OperativeID}_{CampaignName}_..." e.g., "215891_Delta2025NWSL_V2_9.10.xlsx"
                    for att in result["attachments"]:
                        filename = att["filename"]
                        parts = filename.split("_")
                        if parts and parts[0].isdigit():
                            result["operative_id"] = parts[0]
                            context.operative_id = parts[0]
                            context.log("TOOL_A", f"Extracted Operative ID from filename: {parts[0]}")
                            # Extract campaign name (second part of filename)
                            if len(parts) > 1:
                                campaign_part = parts[1]
                                campaign_part = re.sub(r'\.(xlsx?|csv)$', '', campaign_part, flags=re.IGNORECASE)
                                result["campaign_name"] = campaign_part
                                context.campaign_name = campaign_part
                                context.log("TOOL_A", f"Extracted Campaign Name from filename: {campaign_part}")
                            break
                        # Fallback: find first 5+ digit sequence anywhere in the filename
                        m = re.search(r"(\d{5,})", filename)
                        if m:
                            result["operative_id"] = m.group(1)
                            context.operative_id = m.group(1)
                            context.log("TOOL_A", f"Extracted Operative ID from filename: {m.group(1)}")
                            break
                    
                    # Extract Campaign Name from file contents (overrides filename extraction)
                    try:
                        from src.services.sheet_service import TraffickingSheetGenerator
                        gen = TraffickingSheetGenerator()
                        campaign_from_file = gen.extract_campaign_name(result["attachments"][0]["path"])
                        if campaign_from_file:
                            result["campaign_name"] = campaign_from_file
                            context.campaign_name = campaign_from_file
                            context.log("TOOL_A", f"Extracted Campaign Name from file contents: {campaign_from_file}")
                    except Exception as e:
                        context.log("TOOL_A", f"Could not extract Campaign Name from file contents: {e}")
                    
                    # Extract Advertiser from file contents (CLIENT REQUIREMENT: use sheet value, not default!)
                    try:
                        advertiser_from_file = gen.extract_advertiser(result["attachments"][0]["path"])
                        if advertiser_from_file:
                            result["advertiser_name"] = advertiser_from_file
                            context.advertiser_name = advertiser_from_file
                            context.log("TOOL_A", f"Extracted Advertiser from file contents: {advertiser_from_file}")
                        else:
                            context.log("TOOL_A", "No Advertiser found in file - will be skipped in order naming")
                    except Exception as e:
                        context.log("TOOL_A", f"Could not extract Advertiser from file contents: {e}")
            else:
                result["errors"] = validation.get("errors", ["Email validation failed"])

        # Mode 3 (Pattern B): Pub/Sub-triggered run with no explicit email_id.
        # We poll for unread IO emails with Excel attachments, pick one, and process it.
        else:
            from src.services.email_service import EmailService
            email_service = EmailService({})
            if not email_service.is_connected():
                result["errors"].append("Gmail not connected")
                return result

            max_results = int(os.getenv("GMAIL_WATCH_MAX_RESULTS", "3"))
            # Filter to the two valid subjects; reduces chance of processing unrelated unread mail.
            query = (
                "is:unread "
                "(subject:IO_TAGS OR subject:IO_TAGS_FILE) "
                "has:attachment (filename:xls OR filename:xlsx)"
            )
            messages = email_service.poll_inbox(query=query, max_results=max_results)
            if not messages:
                result["errors"].append("No unread IO emails found")
                return result

            # Gmail list() is typically newest-first; for "oldest-first" we reverse the window.
            candidates = list(reversed(messages))
            chosen_id = None
            chosen_validation = None
            for msg in candidates:
                mid = msg.get("id")
                if not mid:
                    continue
                v = email_service.validate_io_email(mid)
                subj = (v.get("subject") or "").strip().upper()
                if v.get("valid") and subj in ("IO_TAGS", "IO_TAGS_FILE"):
                    chosen_id = mid
                    chosen_validation = v
                    break

            if not chosen_id:
                result["errors"].append("No valid IO_TAGS / IO_TAGS_FILE email found in unread window")
                return result

            context.log("TOOL_A", f"Pattern B selected email_id={chosen_id}")
            result["email_id"] = chosen_id

            # Capture original sender + subject for downstream notifications
            context.email_id = chosen_id
            context.io_subject = chosen_validation.get("subject", "")
            context.io_sender_raw = chosen_validation.get("from", "")
            context.io_sender_email = _extract_email_address(context.io_sender_raw)

            # Apply bypass rules based on subject
            subj = (context.io_subject or "").strip().upper()
            if subj == "IO_TAGS":
                context.skip_oms_validation = True
                context.skip_gam_validation = True
                context.log("TOOL_A", "Bypass enabled (IO_TAGS): skipping OMS and GAM validation")
            else:
                context.skip_oms_validation = False
                context.skip_gam_validation = False
                context.log("TOOL_A", "Validation enabled (IO_TAGS_FILE): OMS and GAM validation will run")

            # Download attachments
            import tempfile
            download_dir = tempfile.mkdtemp(prefix="io_attachments_")
            downloaded = email_service.download_attachments(chosen_id, download_dir)
            for path in downloaded:
                filename = os.path.basename(path)
                if filename.endswith(('.xls', '.xlsx')):
                    result["attachments"].append({
                        "path": path,
                        "filename": filename,
                        "type": "excel"
                    })
                    context.attachments.append(path)

            if result["attachments"]:
                result["success"] = True
                
                # Extract Operative ID and Campaign Name from filename (Mode 3)
                # Format: "{OperativeID}_{CampaignName}_..." e.g., "215891_Delta2025NWSL_V2_9.10.xlsx"
                for att in result["attachments"]:
                    filename = att["filename"]
                    parts = filename.split("_")
                    if parts and parts[0].isdigit():
                        result["operative_id"] = parts[0]
                        context.operative_id = parts[0]
                        context.log("TOOL_A", f"Extracted Operative ID from filename: {parts[0]}")
                        # Extract campaign name (second part of filename)
                        if len(parts) > 1:
                            campaign_part = parts[1]
                            campaign_part = re.sub(r'\.(xlsx?|csv)$', '', campaign_part, flags=re.IGNORECASE)
                            result["campaign_name"] = campaign_part
                            context.campaign_name = campaign_part
                            context.log("TOOL_A", f"Extracted Campaign Name from filename: {campaign_part}")
                        break
                    # Fallback: find first 5+ digit sequence
                    m = re.search(r"(\d{5,})", filename)
                    if m:
                        result["operative_id"] = m.group(1)
                        context.operative_id = m.group(1)
                        context.log("TOOL_A", f"Extracted Operative ID from filename: {m.group(1)}")
                        break
                
                # Extract Campaign Name from file contents (overrides filename extraction)
                try:
                    from src.services.sheet_service import TraffickingSheetGenerator
                    gen = TraffickingSheetGenerator()
                    campaign_from_file = gen.extract_campaign_name(result["attachments"][0]["path"])
                    if campaign_from_file:
                        result["campaign_name"] = campaign_from_file
                        context.campaign_name = campaign_from_file
                        context.log("TOOL_A", f"Extracted Campaign Name from file contents: {campaign_from_file}")
                except Exception as e:
                    context.log("TOOL_A", f"Could not extract Campaign Name from file contents: {e}")
                
                # Extract Advertiser from file contents (CLIENT REQUIREMENT: use sheet value, not default!)
                try:
                    advertiser_from_file = gen.extract_advertiser(result["attachments"][0]["path"])
                    if advertiser_from_file:
                        result["advertiser_name"] = advertiser_from_file
                        context.advertiser_name = advertiser_from_file
                        context.log("TOOL_A", f"Extracted Advertiser from file contents: {advertiser_from_file}")
                    else:
                        context.log("TOOL_A", "No Advertiser found in file - will be skipped in order naming")
                except Exception as e:
                    context.log("TOOL_A", f"Could not extract Advertiser from file contents: {e}")
            else:
                result["errors"].append("No valid .xls/.xlsx attachments found on selected email")
        
        # Log result
        if result["success"]:
            context.log("TOOL_A", f"Found {len(result['attachments'])} valid attachment(s)")
            if result["operative_id"]:
                context.log("TOOL_A", f"Extracted Operative ID: {result['operative_id']}")
        else:
            context.log("TOOL_A", f"Validation failed: {result['errors']}")
            context.errors.extend(result["errors"])
        
    except Exception as e:
        logger.exception("Tool A failed")
        result["errors"].append(str(e))
        context.errors.append(f"Tool A error: {e}")
    
    return result


def _mark_context_email_as_read(context: WorkflowContext) -> None:
    """Best-effort mark the processed email as read (Pattern B idempotency)."""
    if not context.email_id:
        return
    try:
        from src.services.email_service import EmailService
        email_service = EmailService({})
        if email_service.is_connected():
            email_service.mark_as_read(context.email_id)
    except Exception:
        # Best-effort; don't fail workflow on mark-as-read issues.
        return


# =============================================================================
# TOOL B: RECORD LOOKUP IN BOOSTR OMS
# =============================================================================

def tool_b_boostr_lookup(context: WorkflowContext,
                          operative_id: str = None) -> Dict[str, Any]:
    """
    Tool B: Record Lookup in Boostr OMS
    
    Functionality:
    - Searches OMS using Operative ID and Campaign Name
    - Verifies existing campaign order record
    - Stops process if no record found
    - Writes results to log
    
    Args:
        context: Shared workflow context
        operative_id: Order/Operative ID to lookup
    
    Returns:
        Dict with lookup results and order details
    """
    context.log("TOOL_B", "Starting Boostr OMS Lookup")
    
    # Client bypass: if email subject is IO_TAGS, skip OMS validation entirely
    if getattr(context, "skip_oms_validation", False):
        order_id = operative_id or context.operative_id
        context.log("TOOL_B", f"Bypass enabled: skipping OMS validation for operative_id={order_id}")
        # Mark success so workflow continues to sheet generation
        return {
            "success": True,
            "operative_id": order_id,
            "order_exists": True,
            "order_active": True,
            "budget_available": True,
            "order_data": {"order_id": order_id, "bypassed": True},
            "errors": []
        }

    # Use provided ID or from context
    order_id = operative_id or context.operative_id
    
    result = {
        "success": False,
        "operative_id": order_id,
        "order_exists": False,
        "order_active": False,
        "budget_available": True,  # Assumed for prototype
        "order_data": {},
        "errors": []
    }
    
    if not order_id:
        result["errors"].append("No Operative ID provided")
        context.log("TOOL_B", "ERROR: No Operative ID")
        return result
    
    try:
        from src.services.boostr_service import BoostrService
        import os
        
        # BoostrService will try: config -> env var -> Secret Manager
        # So we just pass empty config and let BoostrService handle credential lookup
        config = {
            'boostr': {
                'api_url': os.getenv('BOOSTR_API_URL'),
                'api_key': os.getenv('BOOSTR_API_KEY')
            }
        }
        
        boostr = BoostrService(config)
        
        # Enforce real validation when not bypassed (IO_TAGS_FILE requirement).
        # If credentials are missing after BoostrService tried all sources, fail and notify.
        if not boostr.is_configured():
            result["errors"].append("Boostr API credentials not configured")
            context.log("TOOL_B", "ERROR: Missing Boostr API key (cannot validate OMS for IO_TAGS_FILE)")
            _notify_io_sender(
                context=context,
                subject=f"Workflow Paused: OMS Validation Not Available (Operative ID: {order_id})",
                body="We couldn't validate the campaign in the OMS because OMS credentials are not configured for this environment. Please contact support and try again."
            )
            return result
        
        # CLIENT REQUIREMENT: Validate by ID OR Campaign Name, AND Budget > $0
        campaign_name = getattr(context, 'campaign_name', None)
        context.log("TOOL_B", f"Validating OMS: ID={order_id}, Campaign={campaign_name}")
        validation = boostr.validate_order(order_id, campaign_name=campaign_name)
        
        result["order_exists"] = validation.get("exists", False)
        result["order_active"] = validation.get("active", False)
        result["order_data"] = validation.get("order_data", {})
        
        if validation.get("errors"):
            result["errors"] = validation["errors"]
        
        if result["order_exists"] and result["order_active"]:
            result["success"] = True
            context.boostr_order = result["order_data"]
            context.log("TOOL_B", f"Order {order_id} validated successfully")
        else:
            context.log("TOOL_B", f"Order validation failed: {result['errors']}")
            context.errors.extend(result["errors"])

            # Notify the I/O sender about validation failure
            # boostr.is_configured() is True if credentials loaded from Secret Manager
            context.log("TOOL_B", f"Sending failure notification to sender")
            _notify_io_sender(
                context=context,
                subject=f"Ad Trafficking Paused: OMS validation failed (Operative ID: {order_id})",
                body=OMS_NOT_FOUND_MESSAGE if not result["order_exists"] else "The campaign was found in the OMS but is not in an active status. Please activate the campaign in Boostr and resubmit the file."
            )
        
    except Exception as e:
        logger.exception("Tool B failed")
        result["errors"].append(str(e))
        context.errors.append(f"Tool B error: {e}")
    
    return result


# =============================================================================
# TOOL C: GENERATE TRAFFICKING SHEET
# =============================================================================

def tool_c_generate_sheet(context: WorkflowContext,
                           input_file: str = None,
                           output_dir: str = None) -> Dict[str, Any]:
    """
    Tool C: Read Line Mapping/Tags and Generate Trafficking Sheet
    
    Functionality:
    - Uses line mapping and/or tag files
    - Applies preset rules to generate formatted trafficking sheet
    - Creates .xlsx file with professional styling
    - Writes results to log
    
    Args:
        context: Shared workflow context
        input_file: Path to line mapping/VTS file (uses context if not provided)
        output_dir: Output directory for generated sheet
    
    Returns:
        Dict with generation results and sheet path
    """
    context.log("TOOL_C", "Starting Trafficking Sheet Generation")
    
    result = {
        "success": False,
        "input_file": None,
        "output_file": None,
        "operative_id": context.operative_id,
        "row_count": 0,
        "errors": []
    }
    
    try:
        import os
        import tempfile
        from datetime import datetime
        from src.services.sheet_service import TraffickingSheetGenerator
        
        # Determine input file
        if input_file:
            result["input_file"] = input_file
        elif context.attachments:
            result["input_file"] = context.attachments[0]
        else:
            result["errors"].append("No input file available")
            context.log("TOOL_C", "ERROR: No input file")
            return result
        
        # Verify input exists
        if not os.path.exists(result["input_file"]):
            result["errors"].append(f"Input file not found: {result['input_file']}")
            return result
        
        # Setup output - use temp directory for cloud compatibility
        if not output_dir:
            output_dir = tempfile.mkdtemp(prefix="trafficking_output_")
        os.makedirs(output_dir, exist_ok=True)

        # Generate sheet
        generator = TraffickingSheetGenerator()
        
        # Extract operative ID if not set
        if not context.operative_id:
            context.operative_id = generator.extract_operative_id(result["input_file"])
            result["operative_id"] = context.operative_id

        # Output filename requirement: include Operative ID in the name
        operative_id = context.operative_id or result.get("operative_id")
        if operative_id:
            output_file = os.path.join(output_dir, f"Trafficking_Sheet_{operative_id}.xlsx")
        else:
            # Fallback if we truly cannot determine the operative id
            base_name = os.path.splitext(os.path.basename(result["input_file"]))[0]
            output_file = os.path.join(output_dir, f"Trafficking_Sheet_{base_name}.xlsx")
        
        # Generate
        generated_path = generator.generate(result["input_file"], output_file)
        
        if os.path.exists(generated_path):
            result["success"] = True
            result["output_file"] = generated_path
            context.trafficking_sheet_path = generated_path
            
            # Get row count
            import pandas as pd
            structure = generator._detect_file_structure(result["input_file"])
            if structure.get('vts_header_row'):
                df = pd.read_excel(generated_path, sheet_name='Export Layout', 
                                  header=structure['vts_header_row'])
                result["row_count"] = len(df)
            
            context.log("TOOL_C", f"Generated: {generated_path} ({result['row_count']} rows)")
            
            # Upload to GCS for persistence (so approval workflow can retrieve it)
            gcs_path = _upload_sheet_to_gcs(generated_path, operative_id, context)
            if gcs_path:
                result["gcs_path"] = gcs_path
                context.trafficking_sheet_gcs_path = gcs_path
        else:
            result["errors"].append("Sheet generation failed - output not created")
            
    except Exception as e:
        logger.exception("Tool C failed")
        result["errors"].append(str(e))
        context.errors.append(f"Tool C error: {e}")
    
    return result


# =============================================================================
# TOOL D: UPDATE RECORD IN GOOGLE AD MANAGER (GAM)
# =============================================================================

def tool_d_update_gam(context: WorkflowContext,
                       trafficking_sheet: str = None,
                       gam_order_id: str = None) -> Dict[str, Any]:
    """
    Tool D: Update Record in Google Ad Manager (GAM)
    
    Functionality:
    - Updates existing GAM record with trafficking sheet data
    - Creates creative objects using pixel tags
    - Associates creatives and trackers at line level
    - Does NOT auto-activate campaigns
    - Writes results to log
    
    Args:
        context: Shared workflow context
        trafficking_sheet: Path to trafficking sheet
        gam_order_id: GAM order ID to update (optional)
    
    Returns:
        Dict with GAM update results
    """
    context.log("TOOL_D", "Starting GAM Update")
    
    # IO_TAGS mode: skip_gam_validation=True means skip the "order exists?" check
    # but STILL update GAM (create line items, creatives, etc.)
    skip_validation = getattr(context, "skip_gam_validation", False)
    if skip_validation:
        context.log("TOOL_D", f"IO_TAGS mode: skipping GAM order validation for operative_id={context.operative_id}")

    result = {
        "success": False,
        "trafficking_sheet": trafficking_sheet or context.trafficking_sheet_path,
        "gam_order_id": gam_order_id,
        "line_items_updated": 0,
        "line_items_skipped": 0,
        "creatives_created": 0,
        "errors": []
    }
    
    if not result["trafficking_sheet"]:
        result["errors"].append("No trafficking sheet available")
        context.log("TOOL_D", "ERROR: No trafficking sheet")
        return result
    
    try:
        import os
        import pandas as pd
        from src.services.gam_service import GAMService
        
        # Load trafficking sheet data
        if not os.path.exists(result["trafficking_sheet"]):
            result["errors"].append(f"Trafficking sheet not found: {result['trafficking_sheet']}")
            return result
        
        # Read the generated sheet (header is at row 19, 0-indexed)
        df = pd.read_excel(result["trafficking_sheet"], sheet_name='Export Layout', header=19)
        
        context.log("TOOL_D", f"Loaded {len(df)} line items from trafficking sheet")
        
        # Initialize GAM service
        config = {
            'gam': {
                'network_code': os.getenv('GAM_NETWORK_CODE', '6551281'),
                'application_name': os.getenv('GAM_APPLICATION_NAME', 'AdTraffickingAgent')
            }
        }
        gam = GAMService(config)

        # Enforce real GAM validation/update when not bypassed (IO_TAGS_FILE requirement).
        # If the GAM client cannot initialize (e.g., missing googleads.yaml), pause + notify.
        if not gam.client:
            result["errors"].append("GAM client not initialized (missing googleads.yaml / credentials)")
            context.log("TOOL_D", "ERROR: GAM client not initialized (cannot validate/update)")
            _notify_io_sender(
                context=context,
                subject=f"Workflow Paused: Ad Server Validation Not Available (Operative ID: {context.operative_id or 'Unknown'})",
                body="We couldn’t validate the campaign in the Ad Server because Ad Server credentials are not configured for this environment. Please contact support and try again."
            )
            result["success"] = False
            context.status = WorkflowStatus.FAILED
            return result

        # Ensure we have an operative ID for lookup (try context, then sheet column)
        operative_id = context.operative_id
        if not operative_id:
            try:
                col = df.get("Operative ID#")
                if col is not None:
                    first_val = col.dropna().astype(str).head(1).tolist()
                    operative_id = first_val[0] if first_val else None
            except Exception:
                operative_id = None
        if operative_id and operative_id.endswith(".0"):
            operative_id = operative_id[:-2]
        if operative_id and not context.operative_id:
            context.operative_id = operative_id
        
        # Prepare line items from sheet
        line_items = []
        for _, row in df.iterrows():
            line_item = {
                "Line Name": row.get("Line Name", ""),
                "Start Date": row.get("Start Date", ""),
                "End Date": row.get("End Date", ""),
                "Creative Size (Display)": row.get("Creative Size (Display)", ""),
                "Platform": row.get("Platform", ""),
                "Operative ID#": row.get("Operative ID#", ""),
            }
            line_items.append(line_item)
        
        # CLIENT REQUIREMENT:
        # - Order name format: {Advertiser}_{Campaign Name}_{Operative ID} (skip Advertiser if not in sheet)
        # - IO_TAGS mode (skip_validation=True): Can CREATE new orders if not found
        # - IO_TAGS_FILE mode (skip_validation=False): CANNOT create, error if not found
        allow_create = skip_validation  # IO_TAGS can create, IO_TAGS_FILE cannot
        
        advertiser_name = getattr(context, 'advertiser_name', None)
        campaign_name = getattr(context, 'campaign_name', None)
        
        # Log what order name will be
        name_parts = []
        if advertiser_name:
            name_parts.append(advertiser_name)
        if campaign_name:
            name_parts.append(campaign_name)
        name_parts.append(str(context.operative_id))
        expected_name = "_".join(name_parts)
        
        context.log("TOOL_D", f"Mode: {'IO_TAGS (can create)' if allow_create else 'IO_TAGS_FILE (update only)'}")
        context.log("TOOL_D", f"Looking for order: {expected_name}")

        gam_result = gam.create_order_from_trafficking_sheet(
            operative_id=context.operative_id,
            advertiser_name=advertiser_name,
            campaign_name=campaign_name,
            sheet_data=line_items,
            input_file=result["trafficking_sheet"],
            allow_create=allow_create
        )
        
        if gam_result.get('success'):
            result["gam_order_id"] = gam_result.get('order', {}).get('id')
            context.gam_order_id = result["gam_order_id"]
            
            line_items_info = gam_result.get('line_items', {})
            result["line_items_updated"] = len(line_items_info.get('created', []))
            result["line_items_skipped"] = len(line_items_info.get('skipped', []))
            result["creatives_created"] = len(gam_result.get('creatives', {}).get('created', []))
            
            context.log("TOOL_D", f"Created {result['line_items_updated']} line items, skipped {result['line_items_skipped']} (duplicates or already exist)")
            
            # Send success notification with GAM links to sender
            order_id = result["gam_order_id"]
            network_code = os.getenv('GAM_NETWORK_CODE', '6551281')
            gam_order_url = f"https://admanager.google.com/{network_code}#delivery/order/order_overview/order_id={order_id}"
            
            # Build line item links (show created first, then skipped if any)
            line_item_links = []
            
            # Show created line items
            for li in line_items_info.get('created', [])[:5]:
                li_id = li.get('line_item_id')
                li_name = li.get('name', 'Line Item')[:50]
                if li_id:
                    line_item_links.append(f"  - [NEW] {li_name}: https://admanager.google.com/{network_code}#delivery/line_item/detail/line_item_id={li_id}&order_id={order_id}")
            
            if len(line_items_info.get('created', [])) > 5:
                line_item_links.append(f"  ... and {len(line_items_info.get('created', [])) - 5} more new items")
            
            # Show skipped line items (existing in GAM or duplicates in sheet)
            for li in line_items_info.get('skipped', [])[:5]:
                li_id = li.get('line_item_id')
                li_name = li.get('name', 'Line Item')[:50]
                reason = li.get('reason', 'unknown')
                if li_id:
                    line_item_links.append(f"  - [EXISTS] {li_name}: https://admanager.google.com/{network_code}#delivery/line_item/detail/line_item_id={li_id}&order_id={order_id}")
                else:
                    line_item_links.append(f"  - [DUPLICATE] {li_name}")
            
            if len(line_items_info.get('skipped', [])) > 5:
                line_item_links.append(f"  ... and {len(line_items_info.get('skipped', [])) - 5} more skipped items")
            
            success_body = f"""Your ad trafficking request has been completed successfully!

Order ID: {order_id}
Operative ID: {context.operative_id}
Line Items Created: {result['line_items_updated']}
Line Items Skipped: {result['line_items_skipped']} (duplicates in sheet or already exist in GAM)

View Order in Google Ad Manager:
{gam_order_url}

{"Line Items:" if line_item_links else ""}
{chr(10).join(line_item_links) if line_item_links else ""}

Thank you for using the Ad Trafficking System.
"""
            _notify_io_sender(
                context=context,
                subject=f"Ad Trafficking Complete: Order {order_id} (Operative ID: {context.operative_id})",
                body=success_body
            )
            context.log("TOOL_D", f"Sent success notification with GAM links to sender")
        else:
            # GAM operation failed
            gam_errors = gam_result.get('errors', [])
            context.log("TOOL_D", f"GAM operation failed: {gam_errors}")
            
            # Check if this is a "not found" error for IO_TAGS_FILE mode
            not_found_error = any("not found in Google Ad Manager" in str(e) for e in gam_errors)
            
            if not_found_error and not allow_create:
                # IO_TAGS_FILE mode: Order not found - send failure email
                context.log("TOOL_D", "IO_TAGS_FILE mode: Order not found in GAM, sending failure email")
                _notify_io_sender(
                    context=context,
                    subject=f"Ad Trafficking Paused: Ad Server campaign not found (Operative ID: {context.operative_id or 'Unknown'})",
                    body=GAM_NOT_FOUND_MESSAGE
                )
                result["success"] = False
                result["errors"].append("GAM order not found (IO_TAGS_FILE mode requires existing order)")
                context.status = WorkflowStatus.FAILED
                return result
            
            # If order was created despite other issues, still send success
            if gam_result.get('order'):
                order_id = gam_result.get('order', {}).get('id')
                network_code = os.getenv('GAM_NETWORK_CODE', '6551281')
                gam_order_url = f"https://admanager.google.com/{network_code}#delivery/order/order_overview/order_id={order_id}"
                
                success_body = f"""Your ad trafficking request has been processed.

Order ID: {order_id}
Operative ID: {context.operative_id}

View Order in Google Ad Manager:
{gam_order_url}

Note: Some line items may need manual review.

Thank you for using the Ad Trafficking System.
"""
                _notify_io_sender(
                    context=context,
                    subject=f"Ad Trafficking Complete: Order {order_id} (Operative ID: {context.operative_id})",
                    body=success_body
                )
                result["gam_order_id"] = order_id
                context.gam_order_id = order_id
                result["success"] = True
                context.status = WorkflowStatus.COMPLETED
                context.log("TOOL_D", f"GAM update completed with warnings")
                return result
            
            # No order created - this is a real failure
            result["success"] = False
            result["errors"].extend(gam_errors)
            context.status = WorkflowStatus.FAILED
            return result
        
        # Success case
        result["success"] = True
        context.status = WorkflowStatus.COMPLETED
        context.log("TOOL_D", f"GAM update completed: {result.get('line_items_updated', 0)} line items")
        
    except Exception as e:
        logger.exception("Tool D failed")
        result["errors"].append(str(e))
        context.errors.append(f"Tool D error: {e}")
        context.status = WorkflowStatus.FAILED
    
    return result


# =============================================================================
# SEQUENTIAL AGENT ORCHESTRATOR
# =============================================================================

class AdTraffickingSequentialAgent:
    """
    Vertex AI Sequential Agent for Ad Trafficking Workflow.
    
    Orchestrates the execution of Tools A, B, C, D in sequence.
    """
    
    def __init__(self, prototype_mode: bool = True):
        self.prototype_mode = prototype_mode
        self.context = WorkflowContext()
        logger.info(f"Initialized AdTraffickingSequentialAgent (prototype_mode={prototype_mode})")

    def set_up(self):
        """Vertex AI Lifecycle method: Called during initialization."""
        # Initialize any heavier resources here if needed
        pass

    def query(self, email_id: str = None, attachment_path: str = None, 
              mode: str = "full", operative_id: str = None) -> Dict[str, Any]:
        """
        Main entry point for Vertex AI Agent Engine.
        
        Args:
            email_id: Gmail message ID to process
            attachment_path: Direct file path for testing (optional)
            mode: Workflow mode:
                - "full": Run complete workflow (prototype mode - no approval)
                - "planner": Run only Tools A, B, C and send approval email
                - "executor": Run only Tool D (after approval received)
            operative_id: For executor mode - the operative ID to process
        """
        paths = [attachment_path] if attachment_path else None
        
        if mode == "planner":
            return self.run_planner_workflow(email_id=email_id, attachment_paths=paths)
        elif mode == "executor":
            return self.run_executor_workflow(operative_id=operative_id)
        else:
            return self.run_full_workflow(email_id=email_id, attachment_paths=paths)
    
    def run_planner_workflow(self, 
                              email_id: str = None,
                              attachment_paths: List[str] = None) -> Dict[str, Any]:
        """
        Run the Planner Agent workflow (Tools A, B, C).
        
        Args:
            email_id: Gmail message ID to process
            attachment_paths: Direct file paths for testing
        
        Returns:
            Workflow results including trafficking sheet path
        """
        logger.info("=" * 60)
        logger.info("PLANNER AGENT WORKFLOW - START")
        logger.info("=" * 60)

        # Cloud-safe: treat each planner invocation as a new run (stateless per request).
        # This avoids stale attachment paths from previous invocations (e.g., temp files deleted after upload).
        self.context = WorkflowContext()
        
        results = {
            "workflow": "planner",
            "status": "running",
            "tool_a": None,
            "tool_b": None,
            "tool_c": None,
            "trafficking_sheet": None,
            "errors": []
        }
        
        # Tool A: Email Monitor
        results["tool_a"] = tool_a_email_monitor(
            self.context, 
            email_id=email_id,
            attachment_paths=attachment_paths
        )
        
        if not results["tool_a"]["success"]:
            results["status"] = "failed"
            results["errors"].append("Tool A failed - email/attachment validation")
            _mark_context_email_as_read(self.context)
            return results
        
        # Tool B: Boostr Lookup
        results["tool_b"] = tool_b_boostr_lookup(self.context)
        
        if not results["tool_b"]["success"]:
            results["status"] = "failed"
            results["errors"].append("Tool B failed - Boostr validation")
            _mark_context_email_as_read(self.context)
            return results
        
        # Tool C: Generate Sheet
        results["tool_c"] = tool_c_generate_sheet(self.context)
        
        if not results["tool_c"]["success"]:
            results["status"] = "failed"
            results["errors"].append("Tool C failed - sheet generation")
            _mark_context_email_as_read(self.context)
            return results
        
        results["trafficking_sheet"] = self.context.trafficking_sheet_path
        results["status"] = "awaiting_approval"
        self.context.status = WorkflowStatus.AWAITING_APPROVAL

        # Send approval request email back to the original sender
        if self.context.io_sender_email:
            try:
                from src.services.email_service import EmailService
                email_service = EmailService({})
                if email_service.is_connected():
                    operative_id = self.context.operative_id or "Unknown"
                    approval_result = email_service.send_approval_request(
                        recipient=self.context.io_sender_email,
                        order_id=operative_id,
                        sheet_path=self.context.trafficking_sheet_path
                    )
                    if approval_result.get("success"):
                        results["approval_email_sent"] = True
                        results["approval_thread_id"] = approval_result.get("message_id")
                        self.context.log("PLANNER", f"Approval email sent to {self.context.io_sender_email}")
                    else:
                        self.context.log("PLANNER", f"Failed to send approval email: {approval_result.get('error')}")
            except Exception as e:
                self.context.log("PLANNER", f"Error sending approval email: {e}")

        # Save metadata to GCS for executor to retrieve (includes sender email)
        if self.context.operative_id:
            metadata = {
                "sender_email": self.context.io_sender_email,
                "io_subject": self.context.io_subject,
                "operative_id": self.context.operative_id,
                "campaign_name": self.context.campaign_name,
                "advertiser_name": getattr(self.context, "advertiser_name", None),  # From sheet file
                "skip_gam_validation": getattr(self.context, "skip_gam_validation", False)
            }
            _save_metadata_to_gcs(self.context.operative_id, metadata)
            self.context.log("PLANNER", f"Saved metadata to GCS for operative {self.context.operative_id}")

        # Mark the original IO email as read to prevent re-processing
        _mark_context_email_as_read(self.context)
        
        logger.info("=" * 60)
        logger.info("PLANNER AGENT WORKFLOW - COMPLETE")
        logger.info(f"Trafficking Sheet: {results['trafficking_sheet']}")
        logger.info(f"Approval email sent to: {self.context.io_sender_email}")
        logger.info("=" * 60)
        
        return results
    
    def run_executor_workflow(self, operative_id: str = None) -> Dict[str, Any]:
        """
        Run the Executor Agent workflow (Tool D).
        
        Should be called after human approval.
        
        Args:
            operative_id: The operative ID to process (retrieves sheet from GCS)
        
        Returns:
            Workflow results including GAM update status
        """
        logger.info("=" * 60)
        logger.info("EXECUTOR AGENT WORKFLOW - START")
        logger.info("=" * 60)
        
        results = {
            "workflow": "executor",
            "status": "running",
            "operative_id": operative_id,
            "tool_d": None,
            "gam_order_id": None,
            "errors": []
        }
        
        # If operative_id provided, we need to retrieve context from GCS
        if operative_id:
            logger.info(f"Executor mode for operative_id: {operative_id}")
            
            # Create fresh context for this executor run
            self.context = WorkflowContext()
            self.context.operative_id = operative_id
            
            # Retrieve trafficking sheet from GCS
            sheet_path = _download_sheet_from_gcs(operative_id)
            if not sheet_path:
                results["status"] = "failed"
                results["errors"].append(f"Could not retrieve trafficking sheet for {operative_id} from GCS")
                return results
            
            self.context.trafficking_sheet_path = sheet_path
            logger.info(f"Retrieved sheet from GCS: {sheet_path}")
            
            # Load metadata (includes sender email for notifications)
            metadata = _load_metadata_from_gcs(operative_id)
            if metadata:
                self.context.io_sender_email = metadata.get("sender_email")
                self.context.io_subject = metadata.get("io_subject")
                self.context.campaign_name = metadata.get("campaign_name")
                self.context.advertiser_name = metadata.get("advertiser_name")  # From sheet file
                self.context.skip_gam_validation = metadata.get("skip_gam_validation", False)
                logger.info(f"Loaded metadata: sender={self.context.io_sender_email}, advertiser={self.context.advertiser_name}, skip_validation={self.context.skip_gam_validation}")
            else:
                logger.warning(f"No metadata found for {operative_id} - notifications may fail")
        
        # Verify we have what we need
        if not self.context.trafficking_sheet_path:
            results["status"] = "failed"
            results["errors"].append("No trafficking sheet available - run planner first or provide operative_id")
            return results
        
        # Tool D: Update GAM
        results["tool_d"] = tool_d_update_gam(self.context)
        
        if results["tool_d"]["success"]:
            results["status"] = "completed"
            results["gam_order_id"] = results["tool_d"]["gam_order_id"]
        else:
            results["status"] = "failed"
            results["errors"] = results["tool_d"]["errors"]
        
        logger.info("=" * 60)
        logger.info("EXECUTOR AGENT WORKFLOW - COMPLETE")
        logger.info(f"Status: {results['status']}")
        logger.info("=" * 60)
        
        return results
    
    def run_full_workflow(self,
                          email_id: str = None,
                          attachment_paths: List[str] = None) -> Dict[str, Any]:
        """
        Run the complete workflow (Prototype Mode).
        
        Executes Tools A → B → C → D without human approval step.
        
        Args:
            email_id: Gmail message ID to process
            attachment_paths: Direct file paths for testing
        
        Returns:
            Complete workflow results
        """
        logger.info("=" * 60)
        logger.info("FULL WORKFLOW (PROTOTYPE MODE) - START")
        logger.info("=" * 60)

        # Cloud-safe: treat each full workflow invocation as a new run.
        self.context = WorkflowContext()
        
        # Run Planner
        planner_results = self.run_planner_workflow(
            email_id=email_id,
            attachment_paths=attachment_paths
        )
        
        if planner_results["status"] == "failed":
            return {
                "status": "failed",
                "phase": "planner",
                "planner": planner_results,
                "executor": None
            }
        
        # In prototype mode, skip approval and run executor
        if self.prototype_mode:
            logger.info("Prototype Mode: Skipping human approval step")
            self.context.status = WorkflowStatus.APPROVED
        
        # Run Executor
        executor_results = self.run_executor_workflow()

        # Mark processed email as read at the end of the full workflow as well (best-effort)
        _mark_context_email_as_read(self.context)
        
        return {
            "status": executor_results["status"],
            "phase": "completed",
            "planner": planner_results,
            "executor": executor_results,
            "trafficking_sheet": self.context.trafficking_sheet_path,
            "gam_order_id": executor_results.get("gam_order_id"),
            "logs": self.context.logs
        }
    
    def get_workflow_logs(self) -> List[Dict]:
        """Get all workflow logs for Boostr metrics."""
        return self.context.logs
    
    def get_metrics(self) -> Dict[str, Any]:
        """
        Get metrics for Boostr reporting.
        
        Returns dict with:
        - IO ingestion date/time
        - OMS validation date/time
        - Tracking Sheet creation date/time
        - GAM record creation date/time
        - Cycle time
        - Error count
        """
        metrics = {
            "operative_id": self.context.operative_id,
            "status": self.context.status.value,
            "timestamps": {},
            "cycle_time_seconds": None,
            "error_count": len(self.context.errors)
        }
        
        # Extract timestamps from logs
        for log in self.context.logs:
            step = log["step"]
            if "TOOL_A" in step and "timestamps" not in metrics["timestamps"].get("ingestion", {}):
                metrics["timestamps"]["ingestion"] = log["timestamp"]
            elif "TOOL_B" in step:
                metrics["timestamps"]["oms_validation"] = log["timestamp"]
            elif "TOOL_C" in step and "Generated" in log.get("message", ""):
                metrics["timestamps"]["sheet_creation"] = log["timestamp"]
            elif "TOOL_D" in step and "Updated" in log.get("message", ""):
                metrics["timestamps"]["gam_update"] = log["timestamp"]
        
        # Calculate cycle time
        if metrics["timestamps"].get("ingestion") and metrics["timestamps"].get("gam_update"):
            from datetime import datetime
            start = datetime.fromisoformat(metrics["timestamps"]["ingestion"])
            end = datetime.fromisoformat(metrics["timestamps"]["gam_update"])
            metrics["cycle_time_seconds"] = (end - start).total_seconds()
        
        return metrics


# =============================================================================
# VERTEX AI REGISTRATION
# =============================================================================

# No longer using create_adk_agent factory.
# The class AdTraffickingSequentialAgent is deployed directly.


# =============================================================================
# LOCAL TESTING
# =============================================================================

if __name__ == "__main__":
    import sys
    import os
    
    # Add project root to path
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
    
    # Test with sample file
    sample_file = os.path.join(
        os.path.dirname(__file__), "..", "..", "..",
        "Example files", "215891_Delta2025NWSL_V2_9.10.xlsx"
    )
    
    if os.path.exists(sample_file):
        print("=" * 60)
        print("TESTING AD TRAFFICKING SEQUENTIAL AGENT")
        print("=" * 60)
        
        agent = AdTraffickingSequentialAgent(prototype_mode=True)
        results = agent.run_full_workflow(attachment_paths=[sample_file])
        
        print("\n" + "=" * 60)
        print("RESULTS")
        print("=" * 60)
        print(f"Status: {results['status']}")
        print(f"Trafficking Sheet: {results.get('trafficking_sheet')}")
        print(f"GAM Order ID: {results.get('gam_order_id')}")
        
        print("\n" + "=" * 60)
        print("METRICS (for Boostr)")
        print("=" * 60)
        metrics = agent.get_metrics()
        for key, value in metrics.items():
            print(f"  {key}: {value}")
    else:
        print(f"Sample file not found: {sample_file}")
