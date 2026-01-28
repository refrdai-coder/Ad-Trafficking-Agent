"""
Test OMS Validation with IO_TAGS_FILE subject.
Sends email with specific ID and triggers agent with that ID.
"""
import os
import time
import json
import base64
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email import encoders

from google.cloud import secretmanager
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
import vertexai
from vertexai.preview import reasoning_engines

SAMPLE_FILE = r"C:\Users\Administrator\Documents\Treno_Deploy\215891_Delta2025NWSL_V2_9.12.xls"
AGENT_ID = "projects/686190245183/locations/us-central1/reasoningEngines/6618613597490642944"

def main():
    # Get Gmail credentials
    print("Connecting to Gmail...")
    client = secretmanager.SecretManagerServiceClient()
    token_response = client.access_secret_version(
        request={"name": "projects/beckett-app/secrets/gmail-token/versions/latest"}
    )
    token_info = json.loads(token_response.payload.data.decode("UTF-8"))
    credentials = Credentials.from_authorized_user_info(token_info)
    if credentials.expired and credentials.refresh_token:
        credentials.refresh(Request())
    service = build("gmail", "v1", credentials=credentials)
    print("Connected to Gmail!")

    # Send email with IO_TAGS_FILE subject
    print("\nSending IO_TAGS_FILE email...")
    message = MIMEMultipart()
    message["to"] = "insertionorderbox@gmail.com"
    message["subject"] = "IO_TAGS_FILE"  # This should trigger OMS validation
    message.attach(MIMEText("Test for OMS validation", "plain"))

    with open(SAMPLE_FILE, "rb") as f:
        part = MIMEBase("application", "octet-stream")
        part.set_payload(f.read())
        encoders.encode_base64(part)
        part.add_header(
            "Content-Disposition",
            "attachment; filename=215891_Delta2025NWSL_V2_9.12.xls",
        )
        message.attach(part)

    raw = base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")
    result = service.users().messages().send(userId="me", body={"raw": raw}).execute()
    email_id = result["id"]
    print(f"Email sent! ID: {email_id}")

    # Wait for email to be processed
    print("\nWaiting 5 seconds...")
    time.sleep(5)

    # Trigger agent with SPECIFIC email_id
    print(f"\nTriggering agent with email_id={email_id}...")
    vertexai.init(project="beckett-app", location="us-central1")
    agent = reasoning_engines.ReasoningEngine(AGENT_ID)
    response = agent.query(email_id=email_id)

    # Print results
    print("\n" + "=" * 60)
    print("RESULTS")
    print("=" * 60)
    
    status = response.get("status", "unknown")
    phase = response.get("phase", "unknown")
    print(f"Status: {status}")
    print(f"Phase: {phase}")

    planner = response.get("planner", {})
    
    # Tool A
    tool_a = planner.get("tool_a", {})
    print(f"\n[TOOL A] Email Monitor:")
    print(f"  Success: {tool_a.get('success')}")
    print(f"  Operative ID: {tool_a.get('operative_id')}")
    print(f"  Attachments: {len(tool_a.get('attachments', []))}")

    # Tool B - OMS Validation (THIS IS WHAT WE'RE TESTING)
    tool_b = planner.get("tool_b", {})
    print(f"\n[TOOL B] OMS Validation (Boostr):")
    if tool_b:
        print(f"  Success: {tool_b.get('success')}")
        print(f"  Order Exists: {tool_b.get('order_exists')}")
        print(f"  Order Active: {tool_b.get('order_active')}")
        bypassed = tool_b.get("order_data", {}).get("bypassed", False)
        print(f"  BYPASSED: {bypassed}")
        if bypassed:
            print("  *** WARNING: Should NOT be bypassed for IO_TAGS_FILE! ***")
        print(f"  Errors: {tool_b.get('errors', [])}")
    else:
        print("  Not executed")

    # Tool C
    tool_c = planner.get("tool_c", {})
    print(f"\n[TOOL C] Sheet Generation:")
    if tool_c:
        print(f"  Success: {tool_c.get('success')}")
        print(f"  Output: {tool_c.get('output_file')}")
    else:
        print("  Not executed")

    # Errors
    errors = planner.get("errors", [])
    if errors:
        print(f"\nPLANNER ERRORS: {errors}")

    print("\n" + "=" * 60)

if __name__ == "__main__":
    main()

