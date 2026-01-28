"""
Simple Email Polling Script

Run this script to continuously poll for IO emails and process them.
This is a simple alternative to Cloud Functions while you set up proper triggers.

Usage:
    python poll_emails.py
    
Or run in background:
    start /b python poll_emails.py > poll.log 2>&1
"""

import time
import logging
import vertexai
from vertexai.preview import reasoning_engines

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Configuration
PROJECT_ID = "beckett-app"
LOCATION = "us-central1"
AGENT_RESOURCE_ID = "projects/686190245183/locations/us-central1/reasoningEngines/4331910886693273600"
POLL_INTERVAL_SECONDS = 30  # Check every 30 seconds


def main():
    logger.info("=" * 60)
    logger.info("EMAIL POLLING SERVICE STARTED")
    logger.info(f"Agent: {AGENT_RESOURCE_ID}")
    logger.info(f"Poll interval: {POLL_INTERVAL_SECONDS} seconds")
    logger.info("=" * 60)
    
    vertexai.init(project=PROJECT_ID, location=LOCATION)
    agent = reasoning_engines.ReasoningEngine(AGENT_RESOURCE_ID)
    
    while True:
        try:
            logger.info("Polling for new IO emails...")
            
            # Poll mode - processes oldest unread IO_TAGS/IO_TAGS_FILE email
            response = agent.query()
            
            status = response.get("status", "unknown")
            
            if status == "completed":
                logger.info(f"Processed email successfully!")
                planner = response.get("planner", {})
                tool_a = planner.get("tool_a", {})
                logger.info(f"  Operative ID: {tool_a.get('operative_id')}")
                logger.info(f"  Attachments: {len(tool_a.get('attachments', []))}")
            elif status == "failed":
                errors = response.get("errors", [])
                # Check if it's just "no emails found" which is normal
                if any("No unread" in str(e) or "No valid" in str(e) for e in errors):
                    logger.info("No new IO emails found")
                else:
                    logger.warning(f"Processing failed: {errors}")
            else:
                logger.info(f"Status: {status}")
                
        except Exception as e:
            logger.error(f"Error during polling: {e}")
        
        logger.info(f"Sleeping {POLL_INTERVAL_SECONDS} seconds...")
        time.sleep(POLL_INTERVAL_SECONDS)


if __name__ == "__main__":
    main()

