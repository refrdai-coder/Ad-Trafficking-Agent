"""
AUTOMATIC EMAIL PROCESSOR
=========================

This service automatically:
1. Listens to Gmail notifications via Pub/Sub
2. Processes IO emails (IO_TAGS / IO_TAGS_FILE)
3. Waits for approval emails and processes them

Run this script to enable 100% automatic processing.

Architecture:
    Gmail → Pub/Sub → This Script → Agent
    
The Gmail Watch API is already configured to push notifications to Pub/Sub.
This script subscribes to those notifications and triggers the agent.
"""

import json
import logging
import time
import re
from concurrent.futures import TimeoutError
from google.cloud import pubsub_v1
from google.cloud import secretmanager
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
import vertexai
from vertexai.preview import reasoning_engines

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Configuration
PROJECT_ID = "beckett-app"
LOCATION = "us-central1"
SUBSCRIPTION_ID = "gmail-notifications-sub"
PUBSUB_TOPIC = "gmail-notifications"
AGENT_RESOURCE_ID = "projects/686190245183/locations/us-central1/reasoningEngines/1697023629704822784"


class AutoProcessor:
    """Automatic email processor that listens to Pub/Sub and triggers agent."""
    
    def __init__(self):
        self.gmail_service = None
        self.agent = None
        self.last_history_id = None
        
    def setup(self):
        """Initialize connections."""
        logger.info("=" * 60)
        logger.info("AUTOMATIC EMAIL PROCESSOR - STARTING")
        logger.info("=" * 60)
        
        # Initialize Gmail
        logger.info("Connecting to Gmail...")
        self._init_gmail()
        
        # Initialize Agent
        logger.info("Connecting to Vertex AI Agent...")
        vertexai.init(project=PROJECT_ID, location=LOCATION)
        self.agent = reasoning_engines.ReasoningEngine(AGENT_RESOURCE_ID)
        
        # Ensure Pub/Sub subscription exists
        logger.info("Setting up Pub/Sub subscription...")
        self._ensure_subscription()
        
        logger.info("Setup complete!")
        logger.info("=" * 60)
        
    def _init_gmail(self):
        """Initialize Gmail API client."""
        client = secretmanager.SecretManagerServiceClient()
        token_response = client.access_secret_version(
            request={"name": f"projects/{PROJECT_ID}/secrets/gmail-token/versions/latest"}
        )
        token_info = json.loads(token_response.payload.data.decode("UTF-8"))
        credentials = Credentials.from_authorized_user_info(token_info)
        
        if credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
            
        self.gmail_service = build("gmail", "v1", credentials=credentials)
        logger.info("Gmail connected!")
        
    def _ensure_subscription(self):
        """Create Pub/Sub subscription if it doesn't exist."""
        subscriber = pubsub_v1.SubscriberClient()
        subscription_path = subscriber.subscription_path(PROJECT_ID, SUBSCRIPTION_ID)
        topic_path = f"projects/{PROJECT_ID}/topics/{PUBSUB_TOPIC}"
        
        try:
            subscriber.create_subscription(
                request={
                    "name": subscription_path,
                    "topic": topic_path,
                    "ack_deadline_seconds": 60
                }
            )
            logger.info(f"Created subscription: {subscription_path}")
        except Exception as e:
            if "already exists" in str(e).lower():
                logger.info(f"Subscription exists: {subscription_path}")
            else:
                logger.warning(f"Subscription issue: {e}")
                
    def process_notification(self, message):
        """Process a Pub/Sub notification from Gmail Watch."""
        try:
            data = json.loads(message.data.decode("utf-8"))
            logger.info(f"Received notification: {data}")
            
            # Gmail Watch sends historyId
            history_id = data.get("historyId")
            if not history_id:
                logger.warning("No historyId in notification")
                message.ack()
                return
                
            # Check for new emails
            self._check_and_process_emails()
            
            message.ack()
            
        except Exception as e:
            logger.exception(f"Error processing notification: {e}")
            message.nack()
            
    def _check_and_process_emails(self):
        """Check for IO emails and approval emails, process them."""
        
        # Check for IO emails (IO_TAGS / IO_TAGS_FILE)
        io_emails = self._find_io_emails()
        for email_id in io_emails:
            self._process_io_email(email_id)
            
        # Check for approval emails
        approval_emails = self._find_approval_emails()
        for email_id, operative_id in approval_emails:
            self._process_approval_email(email_id, operative_id)
            
    def _find_io_emails(self):
        """Find unread IO emails."""
        try:
            results = self.gmail_service.users().messages().list(
                userId="me",
                q="is:unread (subject:IO_TAGS OR subject:IO_TAGS_FILE) has:attachment",
                maxResults=10
            ).execute()
            
            messages = results.get("messages", [])
            logger.info(f"Found {len(messages)} unread IO email(s)")
            return [m["id"] for m in messages]
            
        except Exception as e:
            logger.error(f"Error finding IO emails: {e}")
            return []
            
    def _find_approval_emails(self):
        """Find unread approval emails. Returns list of (email_id, operative_id)."""
        try:
            # Search for approval replies - look for APPROVED in subject
            results = self.gmail_service.users().messages().list(
                userId="me",
                q="is:unread subject:APPROVED",
                maxResults=10
            ).execute()
            
            messages = results.get("messages", [])
            approvals = []
            
            for msg in messages:
                msg_detail = self.gmail_service.users().messages().get(
                    userId="me", id=msg["id"], format="metadata"
                ).execute()
                
                headers = msg_detail.get("payload", {}).get("headers", [])
                subject = next(
                    (h["value"] for h in headers if h["name"].lower() == "subject"),
                    ""
                )
                
                # Check if it's an approval (has "APPROVED" in subject)
                if "APPROVED" in subject.upper():
                    # Extract operative ID from subject
                    # Pattern: "Re: Trafficking Sheet Ready for Approval - Order XXXXX"
                    match = re.search(r"Order\s*(\d+)", subject, re.IGNORECASE)
                    if match:
                        operative_id = match.group(1)
                        approvals.append((msg["id"], operative_id))
                        
            logger.info(f"Found {len(approvals)} approval email(s)")
            return approvals
            
        except Exception as e:
            logger.error(f"Error finding approval emails: {e}")
            return []
            
    def _process_io_email(self, email_id: str):
        """Process an IO email through the planner workflow."""
        logger.info("=" * 40)
        logger.info(f"PROCESSING IO EMAIL: {email_id}")
        logger.info("=" * 40)
        
        try:
            # Run planner workflow (Tools A, B, C)
            response = self.agent.query(email_id=email_id, mode="planner")
            
            status = response.get("status", "unknown")
            planner = response.get("planner", {})
            
            if status == "awaiting_approval" or planner.get("status") == "awaiting_approval":
                tool_a = planner.get("tool_a", {})
                operative_id = tool_a.get("operative_id", "Unknown")
                logger.info(f"SUCCESS! Operative ID: {operative_id}")
                logger.info(f"Approval email sent. Waiting for approval...")
            else:
                errors = planner.get("errors", response.get("errors", []))
                logger.warning(f"Processing result: {status}, Errors: {errors}")
                
        except Exception as e:
            logger.exception(f"Error processing IO email {email_id}: {e}")
            
    def _process_approval_email(self, email_id: str, operative_id: str):
        """Process an approval email through the executor workflow."""
        logger.info("=" * 40)
        logger.info(f"PROCESSING APPROVAL: Operative ID {operative_id}")
        logger.info("=" * 40)
        
        try:
            # Run executor workflow (Tool D)
            response = self.agent.query(mode="executor", operative_id=operative_id)
            
            status = response.get("status", "unknown")
            
            if status == "completed":
                gam_order_id = response.get("gam_order_id", "N/A")
                logger.info(f"SUCCESS! GAM Order ID: {gam_order_id}")
            else:
                errors = response.get("errors", [])
                logger.warning(f"Executor result: {status}, Errors: {errors}")
                
            # Mark approval email as read
            self.gmail_service.users().messages().modify(
                userId="me",
                id=email_id,
                body={"removeLabelIds": ["UNREAD"]}
            ).execute()
            logger.info(f"Marked approval email {email_id} as read")
            
        except Exception as e:
            logger.exception(f"Error processing approval {operative_id}: {e}")
            
    def run_pubsub_listener(self):
        """Run the Pub/Sub listener."""
        subscriber = pubsub_v1.SubscriberClient()
        subscription_path = subscriber.subscription_path(PROJECT_ID, SUBSCRIPTION_ID)
        
        def callback(message):
            self.process_notification(message)
            
        streaming_pull_future = subscriber.subscribe(
            subscription_path, callback=callback
        )
        
        logger.info(f"Listening on {subscription_path}...")
        logger.info("Waiting for Gmail notifications...")
        logger.info("(Send an email with subject 'IO_TAGS' or 'IO_TAGS_FILE' to test)")
        
        # Keep running
        try:
            streaming_pull_future.result()
        except TimeoutError:
            streaming_pull_future.cancel()
            streaming_pull_future.result()
            
    def run_polling_mode(self, interval_seconds: int = 30):
        """Alternative: Poll for emails periodically."""
        logger.info(f"Running in polling mode (every {interval_seconds}s)")
        
        while True:
            try:
                self._check_and_process_emails()
            except Exception as e:
                logger.error(f"Polling error: {e}")
                
            time.sleep(interval_seconds)


def main():
    """Main entry point."""
    import sys
    
    processor = AutoProcessor()
    processor.setup()
    
    # Check command line args
    if len(sys.argv) > 1 and sys.argv[1] == "--poll":
        # Polling mode (backup if Pub/Sub has issues)
        interval = int(sys.argv[2]) if len(sys.argv) > 2 else 30
        processor.run_polling_mode(interval)
    else:
        # Pub/Sub listener mode (preferred - instant notifications)
        processor.run_pubsub_listener()


if __name__ == "__main__":
    main()

