"""
Cloud Function: Gmail Trigger for Ad Trafficking Agent

Triggered by Pub/Sub when Gmail receives new emails.
Detects email type and triggers appropriate workflow:
- IO_TAGS / IO_TAGS_FILE → Planner workflow (Tools A, B, C)
- Approval reply → Executor workflow (Tool D)
"""

import base64
import json
import logging
import os
import functions_framework
from google.cloud import storage
from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials
from google.cloud import secretmanager

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Configuration
PROJECT_ID = os.getenv("GOOGLE_CLOUD_PROJECT", "beckett-app")
LOCATION = os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1")
AGENT_RESOURCE_ID = os.getenv(
    "AGENT_RESOURCE_ID",
    "projects/686190245183/locations/us-central1/reasoningEngines/3017282007966154752"
)
GCS_BUCKET = os.getenv("GCS_BUCKET", "beckett-app-trafficking-sheets")


def get_secret(secret_id: str) -> str:
    """Fetch secret from Secret Manager."""
    client = secretmanager.SecretManagerServiceClient()
    name = f"projects/{PROJECT_ID}/secrets/{secret_id}/versions/latest"
    response = client.access_secret_version(request={"name": name})
    return response.payload.data.decode("UTF-8")


def get_gmail_service():
    """Initialize Gmail API client."""
    token_json = get_secret("gmail-token")
    token_info = json.loads(token_json)
    credentials = Credentials.from_authorized_user_info(token_info)
    
    if credentials.expired and credentials.refresh_token:
        from google.auth.transport.requests import Request
        credentials.refresh(Request())
    
    return build("gmail", "v1", credentials=credentials)


def get_agent():
    """Get the deployed Vertex AI agent."""
    import vertexai
    from vertexai.preview import reasoning_engines
    
    vertexai.init(project=PROJECT_ID, location=LOCATION)
    return reasoning_engines.ReasoningEngine(AGENT_RESOURCE_ID)


def is_io_email(subject: str) -> bool:
    """Check if email is an IO submission."""
    subject_upper = (subject or "").strip().upper()
    return subject_upper in ("IO_TAGS", "IO_TAGS_FILE")


def is_approval_email(subject: str, body: str) -> tuple:
    """
    Check if email is an approval reply.
    Returns (is_approval, operative_id)
    """
    subject_upper = (subject or "").upper()
    
    # Check for approval pattern: "Re: Trafficking Sheet Ready for Approval - Order XXXXX"
    # with "APPROVED" somewhere in subject or body
    if "TRAFFICKING SHEET READY FOR APPROVAL" in subject_upper:
        # Extract operative ID from subject
        import re
        match = re.search(r"ORDER\s*(\d+)", subject_upper)
        operative_id = match.group(1) if match else None
        
        # Check if approved
        is_approved = "APPROVED" in subject_upper or "APPROVED" in (body or "").upper()
        
        return (is_approved, operative_id)
    
    return (False, None)


def save_sheet_to_gcs(local_path: str, operative_id: str) -> str:
    """Save trafficking sheet to GCS for persistence."""
    client = storage.Client()
    bucket = client.bucket(GCS_BUCKET)
    
    blob_name = f"sheets/{operative_id}/Trafficking_Sheet_{operative_id}.xlsx"
    blob = bucket.blob(blob_name)
    blob.upload_from_filename(local_path)
    
    gcs_path = f"gs://{GCS_BUCKET}/{blob_name}"
    logger.info(f"Saved sheet to {gcs_path}")
    return gcs_path


def get_sheet_from_gcs(operative_id: str) -> str:
    """Download trafficking sheet from GCS to temp location."""
    import tempfile
    
    client = storage.Client()
    bucket = client.bucket(GCS_BUCKET)
    
    blob_name = f"sheets/{operative_id}/Trafficking_Sheet_{operative_id}.xlsx"
    blob = bucket.blob(blob_name)
    
    if not blob.exists():
        logger.error(f"Sheet not found in GCS: {blob_name}")
        return None
    
    local_path = tempfile.mktemp(suffix=".xlsx")
    blob.download_to_filename(local_path)
    logger.info(f"Downloaded sheet from GCS to {local_path}")
    return local_path


@functions_framework.cloud_event
def gmail_trigger(cloud_event):
    """
    Cloud Function entry point - triggered by Pub/Sub.
    
    Gmail Watch API sends notifications to Pub/Sub when new emails arrive.
    This function processes those notifications.
    """
    logger.info("=" * 60)
    logger.info("GMAIL TRIGGER RECEIVED")
    logger.info("=" * 60)
    
    try:
        # Decode Pub/Sub message
        pubsub_data = base64.b64decode(cloud_event.data["message"]["data"]).decode()
        message = json.loads(pubsub_data)
        logger.info(f"Pub/Sub message: {message}")
        
        # Gmail sends historyId in the notification
        history_id = message.get("historyId")
        if not history_id:
            logger.warning("No historyId in notification, skipping")
            return "OK"
        
        # Get Gmail service
        gmail = get_gmail_service()
        
        # Get recent messages (Gmail Watch doesn't give us specific message IDs)
        # We need to check for unread IO_TAGS or approval emails
        
        # Check for IO emails first
        io_results = gmail.users().messages().list(
            userId="me",
            q="is:unread (subject:IO_TAGS OR subject:IO_TAGS_FILE) has:attachment",
            maxResults=5
        ).execute()
        
        io_messages = io_results.get("messages", [])
        
        if io_messages:
            logger.info(f"Found {len(io_messages)} unread IO email(s)")
            
            # Process only ONE email per invocation to reduce race conditions
            msg = io_messages[0]
            process_io_email(gmail, msg["id"])
            
            return "OK"
        
        # Check for approval emails - search for APPROVED in subject OR body
        # First try: APPROVED in subject
        approval_results = gmail.users().messages().list(
            userId="me",
            q="is:unread subject:APPROVED subject:'Order'",
            maxResults=5
        ).execute()
        
        approval_messages = approval_results.get("messages", [])
        
        # Also check for emails with APPROVED in body (not just subject)
        if not approval_messages:
            approval_results2 = gmail.users().messages().list(
                userId="me",
                q="is:unread subject:'Trafficking Sheet Ready for Approval' APPROVED",
                maxResults=5
            ).execute()
            approval_messages = approval_results2.get("messages", [])
        
        if approval_messages:
            logger.info(f"Found {len(approval_messages)} approval email(s)")
            
            # Process only ONE email per invocation to reduce race conditions
            # Other emails will be picked up by subsequent triggers
            msg = approval_messages[0]
            process_approval_email(gmail, msg["id"])
            
            return "OK"
        
        logger.info("No actionable emails found")
        return "OK"
        
    except Exception as e:
        logger.exception(f"Error processing Gmail trigger: {e}")
        return "ERROR"


def process_io_email(gmail, message_id: str):
    """Process an IO submission email."""
    logger.info(f"Processing IO email: {message_id}")
    
    try:
        # CRITICAL: Check if email is still UNREAD before processing
        msg_check = gmail.users().messages().get(
            userId="me", id=message_id, format="minimal"
        ).execute()
        
        if "UNREAD" not in msg_check.get("labelIds", []):
            logger.info(f"IO email {message_id} already processed (not UNREAD), skipping")
            return
        
        # Mark email as read IMMEDIATELY to claim it
        gmail.users().messages().modify(
            userId="me",
            id=message_id,
            body={"removeLabelIds": ["UNREAD"]}
        ).execute()
        logger.info(f"Marked IO email {message_id} as read (claimed for processing)")
        
        # Get agent and run planner workflow
        agent = get_agent()
        
        # Run planner (Tools A, B, C) - mode="planner" stops after generating sheet
        response = agent.query(email_id=message_id, mode="planner")
        
        logger.info(f"Planner response: {response}")
        
        # If successful, save the trafficking sheet to GCS
        if response.get("status") == "awaiting_approval":
            planner = response.get("planner", {})
            tool_c = planner.get("tool_c", {})
            sheet_path = tool_c.get("output_file")
            operative_id = tool_c.get("operative_id")
            
            if sheet_path and operative_id:
                # Note: In the cloud function, we can't access the agent's /tmp/ directly
                # The agent should save to GCS itself
                logger.info(f"Sheet generated: {sheet_path} for operative {operative_id}")
        
        # Mark email as processed (agent should do this)
        logger.info(f"IO email {message_id} processed successfully")
        
    except Exception as e:
        logger.exception(f"Error processing IO email {message_id}: {e}")


def process_approval_email(gmail, message_id: str):
    """Process an approval email and run executor workflow."""
    logger.info(f"Processing approval email: {message_id}")
    
    try:
        # CRITICAL: Check if email is still UNREAD before processing
        # This prevents duplicate processing when multiple Cloud Function instances run concurrently
        msg_check = gmail.users().messages().get(
            userId="me", id=message_id, format="minimal"
        ).execute()
        
        if "UNREAD" not in msg_check.get("labelIds", []):
            logger.info(f"Email {message_id} already processed (not UNREAD), skipping")
            return
        
        # Mark email as read IMMEDIATELY to claim it
        gmail.users().messages().modify(
            userId="me",
            id=message_id,
            body={"removeLabelIds": ["UNREAD"]}
        ).execute()
        logger.info(f"Marked approval email {message_id} as read (claimed for processing)")
        
        # Get email details
        msg = gmail.users().messages().get(
            userId="me", id=message_id, format="full"
        ).execute()
        
        headers = msg.get("payload", {}).get("headers", [])
        subject = next((h["value"] for h in headers if h["name"].lower() == "subject"), "")
        
        # Check if approved and get operative ID
        is_approved, operative_id = is_approval_email(subject, msg.get("snippet", ""))
        
        if not is_approved:
            logger.info(f"Email {message_id} is not an approval")
            return
        
        if not operative_id:
            logger.warning(f"Could not extract operative ID from approval email")
            return
        
        logger.info(f"Approval detected for operative ID: {operative_id}")
        
        # Get agent and run executor workflow
        agent = get_agent()
        
        # Run executor workflow (Tool D: GAM Update)
        logger.info(f"Running executor workflow for operative ID: {operative_id}")
        response = agent.query(mode="executor", operative_id=operative_id)
        
        logger.info(f"Executor response: {response}")
        
        if response.get("status") == "completed":
            logger.info(f"GAM update completed successfully for {operative_id}")
        else:
            logger.error(f"GAM update failed for {operative_id}: {response.get('errors')}")
        
    except Exception as e:
        logger.exception(f"Error processing approval email {message_id}: {e}")


# HTTP endpoint for manual testing
@functions_framework.http
def manual_trigger(request):
    """HTTP endpoint to manually trigger email processing."""
    logger.info("Manual trigger received")
    
    try:
        gmail = get_gmail_service()
        agent = get_agent()
        
        # Check request for specific action
        request_json = request.get_json(silent=True) or {}
        action = request_json.get("action", "poll")
        email_id = request_json.get("email_id")
        
        if action == "poll":
            # Poll for unread IO emails
            response = agent.query()  # Poll mode
            return json.dumps(response), 200
        
        elif action == "process" and email_id:
            # Process specific email
            response = agent.query(email_id=email_id)
            return json.dumps(response), 200
        
        else:
            return json.dumps({"error": "Invalid action"}), 400
            
    except Exception as e:
        logger.exception(f"Error in manual trigger: {e}")
        return json.dumps({"error": str(e)}), 500

