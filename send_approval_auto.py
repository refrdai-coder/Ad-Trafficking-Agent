"""Send approval email programmatically for automatic processing."""
import json
import base64
import sys
from google.cloud import secretmanager
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from email.mime.text import MIMEText

PROJECT_ID = "beckett-app"
GMAIL_ADDRESS = "insertionorderbox@gmail.com"

# Get operative ID from command line
operative_id = sys.argv[1] if len(sys.argv) > 1 else "166052"

print(f"Sending approval email for Order {operative_id}")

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
msg = MIMEText("APPROVED\n\nProceed with GAM update.")
msg["to"] = GMAIL_ADDRESS
msg["subject"] = f"Re: Trafficking Sheet Ready for Approval - Order {operative_id} - APPROVED"

raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
sent = service.users().messages().send(userId="me", body={"raw": raw}).execute()

print(f"Approval email sent! ID: {sent['id']}")
print(f"Subject: {msg['subject']}")

