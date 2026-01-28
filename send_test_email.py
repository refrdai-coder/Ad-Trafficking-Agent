"""Send a test IO_TAGS email to trigger automatic processing."""
import json
import base64
from google.cloud import secretmanager
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email.mime.text import MIMEText
from email import encoders
import sys

PROJECT_ID = "beckett-app"
GMAIL_ADDRESS = "insertionorderbox@gmail.com"

# Default sample file
SAMPLE_FILE = "215891_Delta2025NWSL_V2_9.12.xls"
SUBJECT = "IO_TAGS"

# Allow command line override
if len(sys.argv) > 1:
    SUBJECT = sys.argv[1]
if len(sys.argv) > 2:
    SAMPLE_FILE = sys.argv[2]

print(f"Sending email with subject '{SUBJECT}'")
print(f"Attachment: {SAMPLE_FILE}")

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

# Create email with attachment
msg = MIMEMultipart()
msg["to"] = GMAIL_ADDRESS
msg["subject"] = SUBJECT
msg.attach(MIMEText("Test email for automatic processing.", "plain"))

# Attach file
with open(SAMPLE_FILE, "rb") as f:
    part = MIMEBase("application", "octet-stream")
    part.set_payload(f.read())
    encoders.encode_base64(part)
    part.add_header("Content-Disposition", f"attachment; filename={SAMPLE_FILE}")
    msg.attach(part)

raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
sent = service.users().messages().send(userId="me", body={"raw": raw}).execute()

print(f"Email sent! ID: {sent['id']}")
print("")
print("The automatic processor should pick this up within seconds...")
print("Check the auto_processor terminal for processing status.")

