"""
Boostr OMS API integration for campaign validation and logging.

Supports credentials from:
1. Config dict passed to constructor
2. Environment variables: BOOSTR_API_URL, BOOSTR_API_KEY
3. Secret Manager: 'boostr-api-url', 'boostr-api-key'
"""
import logging
import os
import requests
from typing import Dict, Optional

logger = logging.getLogger(__name__)


def _get_secret(secret_id: str) -> Optional[str]:
    """Helper to get secret from Secret Manager."""
    try:
        from src.utils.secret_manager import get_secret
        return get_secret(secret_id)
    except Exception as e:
        logger.debug(f"Could not load secret {secret_id}: {e}")
        return None


class BoostrService:
    """
    Handles interactions with Boostr Order Management System:
    - Validate campaigns exist and are active
    - Check budget availability
    - Write job status and metrics back to Boostr
    """
    
    def __init__(self, config: Dict):
        self.config = config
        logger.info("Initializing Boostr Service")
        
        # Load API URL: config -> env var -> Secret Manager
        raw_url = (
            config.get('boostr', {}).get('api_url') or
            os.getenv('BOOSTR_API_URL') or
            _get_secret('boostr-api-url') or
            'https://customers-dev.boostr.com/api'  # Default fallback
        )
        # Strip whitespace/newlines from URL (common secret manager issue)
        self.api_url = raw_url.strip() if raw_url else raw_url
        
        # Load API Key: config -> env var -> Secret Manager
        self.api_key = (
            config.get('boostr', {}).get('api_key') or
            config.get('boostr', {}).get('jwt') or
            os.getenv('BOOSTR_API_KEY')
        )
        
        # Try Secret Manager if not found
        if not self.api_key:
            secret_value = _get_secret('boostr-api-key')
            if secret_value:
                # Secret might be JSON like {"jwt": "..."} or raw token
                try:
                    import json
                    parsed = json.loads(secret_value)
                    self.api_key = parsed.get('jwt') or parsed.get('api_key') or secret_value
                except (json.JSONDecodeError, TypeError):
                    self.api_key = secret_value
        
        if self.api_url:
            logger.info(f"Boostr API URL: {self.api_url}")
        if self.api_key:
            logger.info("Boostr API key loaded successfully")
        else:
            logger.warning("Boostr API key not configured")

    def _auth_headers(self) -> Dict[str, str]:
        """
        Build auth headers for Boostr.
        Supports:
          - API key: X-API-KEY
          - JWT: Authorization: Bearer <token>
        """
        token = self.api_key or ""
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

        # Heuristic: JWTs usually start with "eyJ"
        if isinstance(token, str) and token.strip().startswith("eyJ"):
            headers["Authorization"] = f"Bearer {token.strip()}"
        else:
            headers["X-API-KEY"] = str(token).strip()

        return headers
    
    def is_configured(self) -> bool:
        """Check if Boostr service is properly configured."""
        return bool(self.api_url and self.api_key)
    
    def validate_order(self, order_id: str, campaign_name: str = None) -> Dict:
        """
        Validate that an order exists in Boostr OMS (Block B requirement).
        
        Client requirement: Validate by ID OR Campaign Name, AND Budget > $0
        
        Args:
            order_id: Order identifier from tag file (Operative ID)
            campaign_name: Campaign name from tag file (optional, for matching)
            
        Returns:
            Dict with validation results
        """
        logger.info(f"Validating order: {order_id}, campaign_name: {campaign_name}")
        
        validation_result = {
            "exists": False,
            "active": False,
            "order_data": {},
            "errors": []
        }
        
        if not self.api_url or not self.api_key:
            logger.error("Boostr API not configured, cannot validate order")
            return {
                "exists": False,
                "active": False,
                "order_data": {},
                "errors": ["Boostr API credentials not configured"]
            }
        
        try:
            # Boostr API authentication
            headers = self._auth_headers()
            
            # Boostr uses /api/ios endpoint for Insertion Orders
            response = requests.get(
                f"{self.api_url}/ios",
                headers=headers,
                timeout=10
            )
            
            logger.info(f"Boostr API response status: {response.status_code}")
            
            if response.status_code == 200:
                data = response.json()
                
                # Boostr /api/ios returns a list of IOs
                ios = data if isinstance(data, list) else data.get('ios', data.get('data', []))
                
                logger.info(f"Found {len(ios)} IOs in Boostr")
                
                if ios and len(ios) > 0:
                    # CLIENT REQUIREMENT: EXACT MATCH on Campaign Name AND Budget > $0
                    # - (OMS) NAME must EXACTLY match (Tag File) CAMPAIGN NAME
                    # - AND Budget must be > $0
                    # - If either fails, validation fails
                    matched_io = None
                    match_reason = None
                    
                    for io in ios:
                        io_id = str(io.get('id', ''))
                        ext_num = str(io.get('external_io_number', '') or '')
                        io_name = str(io.get('name', '') or '').strip()
                        io_budget = float(io.get('budget', 0) or 0)
                        
                        # EXACT MATCH: (OMS) NAME = (Tag File) CAMPAIGN NAME AND Budget > $0
                        if campaign_name:
                            campaign_name_clean = campaign_name.strip().lower()
                            io_name_lower = io_name.lower()
                            
                            # EXACT match only (case-insensitive)
                            if campaign_name_clean == io_name_lower:
                                # Check budget > $0
                                if io_budget > 0:
                                    matched_io = io
                                    match_reason = f"EXACT Campaign name match ('{io_name}', budget=${io_budget})"
                                    break
                                else:
                                    logger.warning(f"Campaign name matched '{io_name}' but budget is ${io_budget} (must be > $0)")
                        
                        # Also check by ID for backwards compatibility (but still require budget > $0)
                        if ext_num == str(order_id) or io_id == str(order_id):
                            if io_budget > 0:
                                matched_io = io
                                match_reason = f"ID match (ext_num={ext_num}, budget=${io_budget})"
                                break
                            else:
                                logger.warning(f"ID matched {ext_num} but budget is ${io_budget} (must be > $0)")
                    
                    if matched_io:
                        io_budget = float(matched_io.get('budget', 0) or 0)
                        validation_result = {
                            "exists": True,
                            "active": True,
                            "order_data": matched_io,
                            "errors": []
                        }
                        logger.info(f"IO validated: {match_reason}")
                    else:
                        # Build helpful error message
                        available = []
                        for io in ios[:5]:
                            io_ext = io.get('external_io_number', '')
                            io_nm = io.get('name', 'N/A')[:40]
                            io_bgt = io.get('budget', 0)
                            available.append(f"'{io_nm}' (${io_bgt})")
                        
                        validation_result["errors"].append(
                            f"OMS validation failed. "
                            f"Campaign name '{campaign_name or 'N/A'}' not found (exact match required) with budget > $0. "
                            f"Available campaigns: {', '.join(available)}"
                        )
                        logger.warning(f"OMS validation failed for campaign '{campaign_name}'. Available: {available}")
                else:
                    validation_result["errors"].append(f"No IOs found in Boostr")
                    logger.warning(f"No IOs found in Boostr")
                    
            elif response.status_code == 401:
                validation_result["errors"].append("Boostr API authentication failed")
                logger.error(f"Boostr API auth failed: {response.text[:200]}")
            elif response.status_code == 404:
                validation_result["errors"].append(f"Order {order_id} not found in Boostr")
                logger.warning(f"Order {order_id} not found")
            else:
                validation_result["errors"].append(f"Boostr API returned status {response.status_code}")
                logger.error(f"Boostr API error: {response.status_code} - {response.text[:200]}")
            
        except requests.exceptions.RequestException as e:
            logger.error(f"Boostr API request failed: {e}")
            validation_result["errors"].append(f"Connection error: {str(e)}")
        except Exception as e:
            logger.error(f"Boostr validation failed: {e}")
            validation_result["errors"].append(str(e))
        
        return validation_result
    
    def check_budget(self, campaign_id: str, required_amount: float) -> bool:
        """
        Check if sufficient budget remains for the campaign.
        
        Args:
            campaign_id: Campaign identifier
            required_amount: Required budget amount
            
        Returns:
            True if sufficient budget exists
        """
        logger.info(f"Checking budget for campaign: {campaign_id}")
        # TODO: Implement budget check API call
        return True
    
    def log_workflow_step(self, order_id: str, step_name: str, status: str, metadata: Optional[Dict] = None):
        """
        Write workflow status back to Boostr for reporting.
        
        Args:
            order_id: Order ID
            step_name: Workflow step name
            status: Step status (started, completed, failed)
            metadata: Additional metadata to log
        """
        logger.info(f"Logging to Boostr - Order: {order_id}, Step: {step_name}, Status: {status}")
        
        if not self.api_url or not self.api_key:
            logger.warning("Boostr API not configured, skipping log")
            return
        
        try:
            from datetime import datetime
            
            headers = self._auth_headers()
            
            payload = {
                "order_id": order_id,
                "step": step_name,
                "status": status,
                "timestamp": datetime.utcnow().isoformat(),
                "metadata": metadata or {}
            }
            
            response = requests.post(
                f"{self.api_url}/v1/workflow_logs",
                headers=headers,
                json=payload,
                timeout=10
            )
            
            if response.status_code in [200, 201]:
                logger.info(f"Successfully logged workflow step to Boostr")
            else:
                logger.warning(f"Boostr logging returned status {response.status_code}")
                
        except Exception as e:
            logger.error(f"Failed to log to Boostr: {e}")
    
    def write_metrics(self, metrics: Dict):
        """
        Write aggregated metrics to Boostr for analytics.
        
        Args:
            metrics: Dict containing metrics like cycle_time, error_rate, etc.
        """
        logger.info("Writing metrics to Boostr")
        
        if not self.api_url or not self.api_key:
            logger.warning("Boostr API not configured, skipping metrics")
            return
        
        try:
            headers = self._auth_headers()
            
            response = requests.post(
                f"{self.api_url}/v1/metrics",
                headers=headers,
                json=metrics,
                timeout=10
            )
            
            if response.status_code in [200, 201]:
                logger.info("Successfully wrote metrics to Boostr")
            else:
                logger.warning(f"Boostr metrics API returned status {response.status_code}")
                
        except Exception as e:
            logger.error(f"Failed to write metrics to Boostr: {e}")
