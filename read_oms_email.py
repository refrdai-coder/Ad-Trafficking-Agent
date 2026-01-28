"""Read OMS failure email content."""
import json
import base64
from google.cloud import secretmanager
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

client = secretmanager.SecretManagerServiceClient()
token_response = client.access_secret_version(
    request={"name": "projects/beckett-app/secrets/gmail-token/versions/latest"}
)
token_info = json.loads(token_response.payload.data.decode("UTF-8"))
credentials = Credentials.from_authorized_user_info(token_info)
service = build("gmail", "v1", credentials=credentials)

results = service.users().messages().list(
    userId="me", 
    q='in:sent subject:"OMS validation failed" newer_than:1h', 
    maxResults=1
).execute()

msg_id = results.get("messages", [{}])[0].get("id")
if msg_id:
    msg_data = service.users().messages().get(userId="me", id=msg_id, format="full").execute()
    headers = msg_data.get("payload", {}).get("headers", [])
    subject = next((h["value"] for h in headers if h["name"].lower() == "subject"), "N/A")
    to = next((h["value"] for h in headers if h["name"].lower() == "to"), "N/A")
    
    print("=" * 60)
    print(f"Subject: {subject}")
    print(f"To: {to}")
    print("=" * 60)
    
    # Get body
    payload = msg_data.get("payload", {})
    body = ""
    if "body" in payload and payload["body"].get("data"):
        body = base64.urlsafe_b64decode(payload["body"]["data"]).decode("utf-8")
    elif "parts" in payload:
        for part in payload["parts"]:
            if part.get("mimeType") == "text/plain" and part.get("body", {}).get("data"):
                body = base64.urlsafe_b64decode(part["body"]["data"]).decode("utf-8")
                break
    
    print("\nBody:")
    print(body)
else:
    print("No OMS failure email found")

