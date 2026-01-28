"""
Setup Automatic Email Trigger System

This script sets up:
1. Pub/Sub topic for Gmail notifications
2. Gmail Watch API to push to Pub/Sub
3. Cloud Function to process notifications
4. GCS bucket for trafficking sheets

Run this once to enable automatic email processing.
"""

import os
import json
import subprocess
import logging
from google.cloud import pubsub_v1
from google.cloud import storage
from google.cloud import secretmanager
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Configuration
PROJECT_ID = "beckett-app"
LOCATION = "us-central1"
PUBSUB_TOPIC = "gmail-notifications"
GCS_BUCKET = "beckett-app-trafficking-sheets"
CLOUD_FUNCTION_NAME = "gmail-trigger"
AGENT_RESOURCE_ID = "projects/686190245183/locations/us-central1/reasoningEngines/3607675771616755712"


def get_secret(secret_id: str) -> str:
    """Fetch secret from Secret Manager."""
    client = secretmanager.SecretManagerServiceClient()
    name = f"projects/{PROJECT_ID}/secrets/{secret_id}/versions/latest"
    response = client.access_secret_version(request={"name": name})
    return response.payload.data.decode("UTF-8")


def step1_create_pubsub_topic():
    """Create Pub/Sub topic for Gmail notifications."""
    logger.info("=" * 60)
    logger.info("STEP 1: Creating Pub/Sub Topic")
    logger.info("=" * 60)
    
    publisher = pubsub_v1.PublisherClient()
    topic_path = publisher.topic_path(PROJECT_ID, PUBSUB_TOPIC)
    
    try:
        topic = publisher.create_topic(request={"name": topic_path})
        logger.info(f"Created topic: {topic.name}")
    except Exception as e:
        if "already exists" in str(e).lower():
            logger.info(f"Topic already exists: {topic_path}")
        else:
            raise e
    
    # Grant Gmail permission to publish to this topic
    # Gmail's service account needs pubsub.publisher role
    logger.info("Granting Gmail publish permission...")
    
    cmd = [
        "gcloud", "pubsub", "topics", "add-iam-policy-binding", PUBSUB_TOPIC,
        "--member=serviceAccount:gmail-api-push@system.gserviceaccount.com",
        "--role=roles/pubsub.publisher",
        "--project", PROJECT_ID
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode == 0:
        logger.info("Gmail publish permission granted")
    else:
        logger.warning(f"Permission might already exist: {result.stderr}")
    
    return topic_path


def step2_create_gcs_bucket():
    """Create GCS bucket for trafficking sheets."""
    logger.info("=" * 60)
    logger.info("STEP 2: Creating GCS Bucket")
    logger.info("=" * 60)
    
    client = storage.Client()
    
    try:
        bucket = client.create_bucket(GCS_BUCKET, location=LOCATION)
        logger.info(f"Created bucket: {bucket.name}")
    except Exception as e:
        if "already exists" in str(e).lower() or "409" in str(e):
            logger.info(f"Bucket already exists: {GCS_BUCKET}")
        else:
            raise e


def step3_setup_gmail_watch():
    """Set up Gmail Watch API to push notifications to Pub/Sub."""
    logger.info("=" * 60)
    logger.info("STEP 3: Setting up Gmail Watch API")
    logger.info("=" * 60)
    
    # Get Gmail credentials
    token_json = get_secret("gmail-token")
    token_info = json.loads(token_json)
    credentials = Credentials.from_authorized_user_info(token_info)
    
    if credentials.expired and credentials.refresh_token:
        credentials.refresh(Request())
    
    gmail = build("gmail", "v1", credentials=credentials)
    
    # Set up watch on inbox
    topic_name = f"projects/{PROJECT_ID}/topics/{PUBSUB_TOPIC}"
    
    request_body = {
        "topicName": topic_name,
        "labelIds": ["INBOX"],
        "labelFilterBehavior": "INCLUDE"
    }
    
    try:
        response = gmail.users().watch(userId="me", body=request_body).execute()
        logger.info(f"Gmail Watch set up successfully!")
        logger.info(f"  History ID: {response.get('historyId')}")
        logger.info(f"  Expiration: {response.get('expiration')}")
        
        # Watch expires after ~7 days, need to refresh periodically
        # In production, set up a Cloud Scheduler to call watch() daily
        
    except Exception as e:
        logger.error(f"Failed to set up Gmail Watch: {e}")
        raise e
    
    return response


def step4_deploy_cloud_function():
    """Deploy the Cloud Function."""
    logger.info("=" * 60)
    logger.info("STEP 4: Deploying Cloud Function")
    logger.info("=" * 60)
    
    # Deploy using gcloud
    cmd = [
        "gcloud", "functions", "deploy", CLOUD_FUNCTION_NAME,
        "--gen2",
        "--runtime", "python311",
        "--region", LOCATION,
        "--source", "cloud_function",
        "--entry-point", "gmail_trigger",
        "--trigger-topic", PUBSUB_TOPIC,
        "--set-env-vars", f"GOOGLE_CLOUD_PROJECT={PROJECT_ID},GOOGLE_CLOUD_LOCATION={LOCATION},AGENT_RESOURCE_ID={AGENT_RESOURCE_ID},GCS_BUCKET={GCS_BUCKET}",
        "--memory", "512MB",
        "--timeout", "540s",
        "--project", PROJECT_ID,
        "--quiet"
    ]
    
    logger.info(f"Running: {' '.join(cmd)}")
    
    result = subprocess.run(cmd, capture_output=True, text=True)
    
    if result.returncode == 0:
        logger.info("Cloud Function deployed successfully!")
        logger.info(result.stdout)
    else:
        logger.error(f"Deployment failed: {result.stderr}")
        raise Exception(result.stderr)


def step5_deploy_http_function():
    """Deploy HTTP endpoint for manual triggering."""
    logger.info("=" * 60)
    logger.info("STEP 5: Deploying HTTP Trigger Function")
    logger.info("=" * 60)
    
    cmd = [
        "gcloud", "functions", "deploy", f"{CLOUD_FUNCTION_NAME}-http",
        "--gen2",
        "--runtime", "python311",
        "--region", LOCATION,
        "--source", "cloud_function",
        "--entry-point", "manual_trigger",
        "--trigger-http",
        "--allow-unauthenticated",  # For testing; secure in production
        "--set-env-vars", f"GOOGLE_CLOUD_PROJECT={PROJECT_ID},GOOGLE_CLOUD_LOCATION={LOCATION},AGENT_RESOURCE_ID={AGENT_RESOURCE_ID},GCS_BUCKET={GCS_BUCKET}",
        "--memory", "512MB",
        "--timeout", "540s",
        "--project", PROJECT_ID,
        "--quiet"
    ]
    
    logger.info(f"Running: {' '.join(cmd)}")
    
    result = subprocess.run(cmd, capture_output=True, text=True)
    
    if result.returncode == 0:
        logger.info("HTTP Function deployed successfully!")
        # Extract URL from output
        for line in result.stdout.split('\n'):
            if 'url:' in line.lower() or 'uri:' in line.lower():
                logger.info(f"  {line}")
    else:
        logger.error(f"Deployment failed: {result.stderr}")
        # Don't raise - HTTP endpoint is optional


def main():
    """Run all setup steps."""
    print("=" * 60)
    print("AUTOMATIC EMAIL TRIGGER SETUP")
    print("=" * 60)
    print(f"Project: {PROJECT_ID}")
    print(f"Region: {LOCATION}")
    print(f"Pub/Sub Topic: {PUBSUB_TOPIC}")
    print(f"GCS Bucket: {GCS_BUCKET}")
    print(f"Agent: {AGENT_RESOURCE_ID}")
    print("=" * 60)
    
    input("Press Enter to continue or Ctrl+C to cancel...")
    
    try:
        step1_create_pubsub_topic()
        step2_create_gcs_bucket()
        step3_setup_gmail_watch()
        step4_deploy_cloud_function()
        step5_deploy_http_function()
        
        print("\n" + "=" * 60)
        print("SETUP COMPLETE!")
        print("=" * 60)
        print("""
The automatic trigger system is now active:

1. When a new email arrives at insertionorderbox@gmail.com:
   - Gmail sends notification to Pub/Sub
   - Cloud Function is triggered
   - Function checks if it's IO_TAGS/IO_TAGS_FILE or approval
   - Appropriate agent workflow runs automatically

2. Gmail Watch expires after ~7 days
   - Set up Cloud Scheduler to refresh watch daily (recommended)

3. To test manually:
   - Send email with subject 'IO_TAGS' to insertionorderbox@gmail.com
   - Watch Cloud Function logs in Cloud Console

4. View logs:
   https://console.cloud.google.com/functions/details/{LOCATION}/{CLOUD_FUNCTION_NAME}?project={PROJECT_ID}
""")
        
    except Exception as e:
        logger.error(f"Setup failed: {e}")
        raise


if __name__ == "__main__":
    main()

