"""Set up Gmail Watch API to push notifications to Pub/Sub."""
import json
from google.cloud import secretmanager
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build

PROJECT_ID = "beckett-app"
PUBSUB_TOPIC = "gmail-notifications"

print("STEP 3: Setting up Gmail Watch API")

# Get Gmail credentials
client = secretmanager.SecretManagerServiceClient()
token_response = client.access_secret_version(
    request={"name": f"projects/{PROJECT_ID}/secrets/gmail-token/versions/latest"}
)
token_info = json.loads(token_response.payload.data.decode("UTF-8"))
credentials = Credentials.from_authorized_user_info(token_info)

if credentials.expired and credentials.refresh_token:
    credentials.refresh(Request())
    print("Token refreshed")

gmail = build("gmail", "v1", credentials=credentials)

# Set up watch
topic_name = f"projects/{PROJECT_ID}/topics/{PUBSUB_TOPIC}"
request_body = {
    "topicName": topic_name,
    "labelIds": ["INBOX"],
    "labelFilterBehavior": "INCLUDE"
}

try:
    response = gmail.users().watch(userId="me", body=request_body).execute()
    print("Gmail Watch set up successfully!")
    print(f"  History ID: {response.get('historyId')}")
    print(f"  Expiration: {response.get('expiration')}")
    
    # Convert expiration to readable date
    import datetime
    exp_ms = int(response.get("expiration", 0))
    exp_date = datetime.datetime.fromtimestamp(exp_ms / 1000)
    print(f"  Expires: {exp_date}")
except Exception as e:
    print(f"Error: {e}")

