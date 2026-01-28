import os
import vertexai
from vertexai.preview import reasoning_engines
import logging

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# REPLACE WITH YOUR DEPLOYED AGENT RESOURCE ID
# (You will get this from the deployment output or Cloud Console)
# Format: "projects/PROJECT_ID/locations/LOCATION/reasoningEngines/RESOURCE_ID"
AGENT_RESOURCE_ID = "projects/686190245183/locations/us-central1/reasoningEngines/5148751269107597312"

def test_agent():
    """
    Test the deployed Vertex AI Agent.
    """
    project_id = os.getenv("GOOGLE_CLOUD_PROJECT", "beckett-app")
    location = os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    
    logger.info(f"Initializing Vertex AI (Project: {project_id})...")
    vertexai.init(project=project_id, location=location)
    
    try:
        logger.info(f"Connecting to remote agent: {AGENT_RESOURCE_ID}")
        remote_agent = reasoning_engines.ReasoningEngine(AGENT_RESOURCE_ID)
        
        logger.info("Agent connected. Sending query...")
        
        # Test Case 1: Trigger with a mock email ID (Simulated)
        # Note: In real life, this ID needs to exist in your Gmail.
        # If it doesn't, the agent will log "Email validation failed".
        response = remote_agent.query(
            email_id="mock-email-id-123",
            # Optional: Provide a path if your agent supports direct file pathing in cloud (requires GCS)
            # attachment_path="gs://beckett-app-staging/test_data/sample.xlsx" 
        )
        
        logger.info("=" * 60)
        logger.info("AGENT RESPONSE")
        logger.info("=" * 60)
        logger.info(response)
        
    except Exception as e:
        logger.error(f"Test failed: {e}")

if __name__ == "__main__":
    test_agent()

