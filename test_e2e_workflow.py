"""
End-to-End Workflow Test for Ad Trafficking Agent.

This script:
1. Sends a test email with the sample I/O file to the monitored Gmail
2. Triggers the deployed agent to process it
3. Shows the results
"""
import os
import sys
import time
import json
import base64
import logging
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email import encoders

# Add project to path
sys.path.insert(0, os.path.dirname(__file__))

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Configuration
SAMPLE_FILE = r"C:\Users\Administrator\Documents\Treno_Deploy\215891_Delta2025NWSL_V2_9.12.xls"
AGENT_RESOURCE_ID = "projects/686190245183/locations/us-central1/reasoningEngines/7766750027493408768"
PROJECT_ID = "beckett-app"
LOCATION = "us-central1"


def get_gmail_service():
    """Get Gmail service using the same credentials as the agent."""
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
    
    # Try to get credentials from Secret Manager
    try:
        from google.cloud import secretmanager
        client = secretmanager.SecretManagerServiceClient()
        
        # Get token
        token_name = f"projects/{PROJECT_ID}/secrets/gmail-token/versions/latest"
        token_response = client.access_secret_version(request={"name": token_name})
        token_json = token_response.payload.data.decode("UTF-8")
        
        token_info = json.loads(token_json)
        credentials = Credentials.from_authorized_user_info(token_info)
        
        # Refresh if expired
        if credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
            logger.info("Refreshed OAuth token")
        
        service = build('gmail', 'v1', credentials=credentials)
        
        # Get the email address of the authenticated user
        profile = service.users().getProfile(userId='me').execute()
        email_address = profile.get('emailAddress')
        logger.info(f"Connected to Gmail: {email_address}")
        
        return service, email_address
        
    except Exception as e:
        logger.error(f"Failed to initialize Gmail: {e}")
        return None, None


def send_test_email(service, to_email: str, attachment_path: str, subject: str = "IO_TAGS"):
    """
    Send a test email with the sample I/O file as attachment.
    
    Args:
        service: Gmail API service
        to_email: Target email address
        attachment_path: Path to the attachment file
        subject: Email subject (IO_TAGS or IO_TAGS_FILE)
    """
    logger.info(f"Sending test email to: {to_email}")
    logger.info(f"Subject: {subject}")
    logger.info(f"Attachment: {attachment_path}")
    
    try:
        message = MIMEMultipart()
        message['to'] = to_email
        message['subject'] = subject
        message.attach(MIMEText(f"Test email for Ad Trafficking Agent.\n\nAttachment: {os.path.basename(attachment_path)}", 'plain'))
        
        # Attach the file
        with open(attachment_path, 'rb') as f:
            part = MIMEBase('application', 'octet-stream')
            part.set_payload(f.read())
            encoders.encode_base64(part)
            part.add_header('Content-Disposition', f'attachment; filename={os.path.basename(attachment_path)}')
            message.attach(part)
        
        raw_message = base64.urlsafe_b64encode(message.as_bytes()).decode('utf-8')
        result = service.users().messages().send(userId='me', body={'raw': raw_message}).execute()
        
        message_id = result.get('id')
        logger.info(f"[OK] Email sent! Message ID: {message_id}")
        return message_id
        
    except Exception as e:
        logger.error(f"[FAIL] Failed to send email: {e}")
        return None


def trigger_agent(email_id: str = None):
    """
    Trigger the deployed agent.
    
    Args:
        email_id: Optional specific email ID to process
    """
    import vertexai
    from vertexai.preview import reasoning_engines
    
    logger.info("Initializing Vertex AI...")
    vertexai.init(project=PROJECT_ID, location=LOCATION)
    
    logger.info(f"Connecting to agent: {AGENT_RESOURCE_ID}")
    remote_agent = reasoning_engines.ReasoningEngine(AGENT_RESOURCE_ID)
    
    logger.info("Triggering agent workflow...")
    
    if email_id:
        # Process specific email
        response = remote_agent.query(email_id=email_id)
    else:
        # Poll inbox mode (will find unread IO_TAGS emails)
        response = remote_agent.query()
    
    return response


def print_results(response):
    """Pretty print the workflow results."""
    print("\n" + "=" * 70)
    print("WORKFLOW RESULTS")
    print("=" * 70)
    
    status = response.get('status', 'unknown')
    phase = response.get('phase', 'unknown')
    
    if status == 'completed':
        print(f"[OK] STATUS: {status.upper()}")
    elif status == 'failed':
        print(f"[FAIL] STATUS: {status.upper()}")
    else:
        print(f"[...] STATUS: {status.upper()}")
    
    print(f"   Phase: {phase}")
    
    # Planner results
    planner = response.get('planner', {})
    if planner:
        print("\n[TOOL A] Email Monitor:")
        tool_a = planner.get('tool_a', {})
        if tool_a.get('success'):
            print(f"   [OK] Found {len(tool_a.get('attachments', []))} attachment(s)")
            print(f"   Operative ID: {tool_a.get('operative_id', 'N/A')}")
        else:
            print(f"   [FAIL] {tool_a.get('errors', ['Unknown'])}")
        
        print("\n[TOOL B] Boostr Lookup:")
        tool_b = planner.get('tool_b', {})
        if tool_b:
            if tool_b.get('success'):
                print(f"   [OK] Order validated")
                if tool_b.get('order_data', {}).get('bypassed'):
                    print(f"   (Bypassed - IO_TAGS mode)")
            else:
                print(f"   [FAIL] {tool_b.get('errors', ['Unknown'])}")
        else:
            print("   [SKIP] Not executed")
        
        print("\n[TOOL C] Sheet Generation:")
        tool_c = planner.get('tool_c', {})
        if tool_c:
            if tool_c.get('success'):
                print(f"   [OK] Generated: {tool_c.get('output_file', 'N/A')}")
                print(f"   Rows: {tool_c.get('row_count', 0)}")
            else:
                print(f"   [FAIL] {tool_c.get('errors', ['Unknown'])}")
        else:
            print("   [SKIP] Not executed")
    
    # Executor results
    executor = response.get('executor', {})
    if executor:
        print("\n[TOOL D] GAM Update:")
        tool_d = executor.get('tool_d', {})
        if tool_d:
            if tool_d.get('success'):
                print(f"   [OK] GAM Order ID: {tool_d.get('gam_order_id', 'N/A')}")
                print(f"   Line items updated: {tool_d.get('line_items_updated', 0)}")
                print(f"   Creatives created: {tool_d.get('creatives_created', 0)}")
            else:
                print(f"   [FAIL] {tool_d.get('errors', ['Unknown'])}")
        else:
            print("   [SKIP] Not executed")
    
    # Errors
    errors = response.get('planner', {}).get('errors', []) + response.get('executor', {}).get('errors', [])
    if errors:
        print("\n[ERRORS]:")
        for err in errors:
            print(f"   - {err}")
    
    print("\n" + "=" * 70)


def main():
    """Main test function."""
    print("=" * 70)
    print("AD TRAFFICKING AGENT - END-TO-END TEST")
    print("=" * 70)
    
    # Check sample file exists
    if not os.path.exists(SAMPLE_FILE):
        logger.error(f"Sample file not found: {SAMPLE_FILE}")
        return
    
    logger.info(f"Using sample file: {SAMPLE_FILE}")
    
    # Step 1: Get Gmail service
    print("\n[STEP 1] Connecting to Gmail...")
    service, email_address = get_gmail_service()
    
    if not service:
        logger.error("Cannot proceed without Gmail connection")
        return
    
    # Step 2: Send test email
    print("\n[STEP 2] Sending test email...")
    # Send to ourselves (the monitored inbox)
    message_id = send_test_email(
        service=service,
        to_email=email_address,  # Send to the same account being monitored
        attachment_path=SAMPLE_FILE,
        subject="IO_TAGS"  # Use IO_TAGS to bypass OMS/GAM validation
    )
    
    if not message_id:
        logger.error("Failed to send test email")
        return
    
    # Step 3: Wait for email to arrive
    print("\n[STEP 3] Waiting 5 seconds for email to arrive...")
    time.sleep(5)
    
    # Step 4: Trigger agent
    print("\n[STEP 4] Triggering agent...")
    try:
        response = trigger_agent()
        print_results(response)
    except Exception as e:
        logger.error(f"Agent execution failed: {e}")


if __name__ == "__main__":
    main()

