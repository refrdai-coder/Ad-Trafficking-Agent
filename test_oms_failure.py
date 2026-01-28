"""Test OMS failure notification."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ["GOOGLE_CLOUD_PROJECT"] = "beckett-app"

from adk_sequential_agent import WorkflowContext, tool_b_boostr_lookup

# Create context with IO_TAGS_FILE settings
context = WorkflowContext()
context.operative_id = "215891"  # NOT in Boostr
context.io_sender_email = "insertionorderbox@gmail.com"
context.io_subject = "IO_TAGS_FILE"
context.skip_oms_validation = False
context.skip_gam_validation = False

print("=" * 60)
print("TESTING TOOL B OMS LOOKUP FOR 215891 (NOT IN BOOSTR)")
print("=" * 60)
print(f"Operative ID: {context.operative_id}")
print(f"Sender: {context.io_sender_email}")
print(f"Skip OMS: {context.skip_oms_validation}")
print()

result = tool_b_boostr_lookup(context, operative_id="215891")

print()
print("RESULT:")
print(f"  Success: {result.get('success')}")
print(f"  Order Exists: {result.get('order_exists')}")
print(f"  Errors: {result.get('errors')}")
print()

# Check context errors
print("CONTEXT ERRORS:")
for err in context.errors:
    print(f"  - {err}")

# Check if notification was sent by looking for recent sent emails
print()
print("Checking for OMS failure email sent...")
import json
from google.cloud import secretmanager
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

client = secretmanager.SecretManagerServiceClient()
token_response = client.access_secret_version(
    request={"name": f"projects/beckett-app/secrets/gmail-token/versions/latest"}
)
token_info = json.loads(token_response.payload.data.decode("UTF-8"))
credentials = Credentials.from_authorized_user_info(token_info)
service = build("gmail", "v1", credentials=credentials)

results = service.users().messages().list(
    userId="me",
    q='in:sent subject:"OMS" newer_than:1h',
    maxResults=5
).execute()

messages = results.get("messages", [])
print(f"Found {len(messages)} OMS-related emails in last hour")

