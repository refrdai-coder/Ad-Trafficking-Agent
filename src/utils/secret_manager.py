import os
from google.cloud import secretmanager
import logging

logger = logging.getLogger(__name__)

def get_secret(secret_id: str, version_id: str = "latest") -> str:
    """
    Access a secret version from Google Secret Manager.
    
    Args:
        secret_id: The ID of the secret (e.g., 'gmail-token').
        version_id: The version of the secret (default: 'latest').
        
    Returns:
        The secret payload as a string, or None if failed.
    """
    project_id = os.getenv("GOOGLE_CLOUD_PROJECT")
    if not project_id:
        # Fallback: try to get project ID from default credentials
        try:
            import google.auth
            _, project_id = google.auth.default()
        except Exception:
            pass
            
    if not project_id:
        logger.warning("Could not determine Google Cloud Project ID for Secret Manager.")
        return None

    client = secretmanager.SecretManagerServiceClient()
    name = f"projects/{project_id}/secrets/{secret_id}/versions/{version_id}"

    try:
        response = client.access_secret_version(request={"name": name})
        payload = response.payload.data.decode("UTF-8")
        logger.info(f"Successfully loaded secret: {secret_id}")
        return payload
    except Exception as e:
        logger.warning(f"Failed to access secret {secret_id}: {e}")
        return None

