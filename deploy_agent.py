import os
import vertexai
from vertexai.preview import reasoning_engines
from adk_sequential_agent import AdTraffickingSequentialAgent
import logging

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def deploy_agent():
    """
    Deploys the Ad Trafficking Agent to Vertex AI Agent Engine.
    """
    # 1. Configuration
    # Replace these with your actual project details or set via environment variables
    project_id = os.getenv("GOOGLE_CLOUD_PROJECT", "beckett-app")
    location = os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    staging_bucket = os.getenv("GCS_STAGING_BUCKET", "gs://beckett-app-staging")

    if project_id == "YOUR_PROJECT_ID" or staging_bucket == "gs://YOUR_STAGING_BUCKET":
        logger.error("Please update the project_id and staging_bucket in the script or environment variables.")
        return

    logger.info(f"Initializing Vertex AI (Project: {project_id}, Location: {location})")
    vertexai.init(project=project_id, location=location, staging_bucket=staging_bucket)

    # 2. Create the Agent Instance
    # We instantiate the class directly now
    logger.info("Creating local agent instance...")
    try:
        # Initialize with default params
        agent = AdTraffickingSequentialAgent()
    except Exception as e:
        logger.error(f"Failed to create agent instance: {e}")
        return

    # 3. Define Requirements
    # PINNED VERSIONS to avoid pip resolution-too-deep errors with googleads
    requirements = [
        "google-cloud-aiplatform>=1.38.0",
        "google-api-python-client>=2.100.0",
        "google-auth>=2.23.0",
        "google-auth-oauthlib>=1.1.0",
        "google-auth-httplib2>=0.1.1",
        # Google Ad Manager - pin versions to avoid dependency hell
        "googleads==48.0.0",
        "lxml>=5.0.0",
        "zeep>=4.2.0",
        "PyYAML>=6.0.1",
        # Data processing - pinned to avoid conflicts
        "pandas>=2.0.0",
        "numpy>=1.24.0",
        "openpyxl>=3.1.0",
        "XlsxWriter>=3.1.0",
        "xlrd>=2.0.1",  # For reading .xls files
        # Other
        "requests>=2.31.0",
        "python-dotenv>=1.0.0",
        "google-generativeai>=0.3.0",
        "google-cloud-secret-manager>=2.16.0",
        "google-cloud-logging>=3.8.0",
        "google-cloud-storage>=2.10.0",
    ]

    # 4. Deploy to Reasoning Engine
    logger.info("Deploying to Vertex AI Reasoning Engine...")
    try:
        remote_agent = reasoning_engines.ReasoningEngine.create(
            agent,
            requirements=requirements,
            display_name="AdTraffickingAgent",
            description="Sequential agent for Ad Trafficking workflow (Email -> Boostr -> Sheet -> GAM)",
            # Upload the main agent file AND the 'src' folder
            extra_packages=["./adk_sequential_agent.py", "./src"]
        )
        
        logger.info("=" * 60)
        logger.info("DEPLOYMENT SUCCESSFUL")
        logger.info(f"Agent Resource Name: {remote_agent.resource_name}")
        logger.info("=" * 60)
        
        return remote_agent

    except Exception as e:
        logger.error(f"Deployment failed: {e}")
        return None

if __name__ == "__main__":
    deploy_agent()

