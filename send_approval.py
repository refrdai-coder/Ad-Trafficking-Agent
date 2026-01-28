"""Send an approval email to trigger executor workflow."""
import json
import base64
from google.cloud import secretmanager
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from email.mime.text import MIMEText
import sys

PROJECT_ID = "beckett-app"
GMAIL_ADDRESS = "insertionorderbox@gmail.com"

# Get operative ID from command line or default
OPERATIVE_ID = sys.argv[1] if len(sys.argv) > 1 else "215891"

print(f"Sending approval for Order {OPERATIVE_ID}")

# Get Gmail credentials
client = secretmanager.SecretManagerServiceClient()
token_response = client.access_secret_version(
    request={"name": f"projects/{PROJECT_ID}/secrets/gmail-token/versions/latest"}
)
token_info = json.loads(token_response.payload.data.decode("UTF-8"))
credentials = Credentials.from_authorized_user_info(token_info)
if credentials.expired and credentials.refresh_token:
    credentials.refresh(Request())

service = build("gmail", "v1", credentials=credentials)

# Create approval email
msg = MIMEText("APPROVED - Please proceed with GAM update.")
msg["to"] = GMAIL_ADDRESS
msg["subject"] = f"Re: Trafficking Sheet Ready for Approval - Order {OPERATIVE_ID} - APPROVED"

raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
sent = service.users().messages().send(userId="me", body={"raw": raw}).execute()

print(f"Approval email sent! ID: {sent['id']}")
print("")
print("The automatic processor should detect this and run Tool D...")

