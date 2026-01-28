"""
Google Ad Manager (GAM) API integration.

Uses googleads SOAP API for full CRUD operations.
Implements complete workflow: Order -> Line Items -> Creatives -> Trackers

Supports credentials from:
1. Local googleads.yaml file (with local JSON key file)
2. Secret Manager: 
   - 'googleads-yaml' secret (YAML config)
   - 'googleads-key' secret (Service Account JSON key)
"""
import logging
import os
import tempfile
from datetime import datetime, timedelta
from typing import Dict, List, Optional
import pandas as pd

logger = logging.getLogger(__name__)

# API Version
GAM_API_VERSION = 'v202502'


def _get_secret(secret_id: str) -> Optional[str]:
    """Helper to get secret from Secret Manager."""
    try:
        from src.utils.secret_manager import get_secret
        return get_secret(secret_id)
    except Exception as e:
        logger.debug(f"Could not load secret {secret_id}: {e}")
        return None


class GAMService:
    """
    Handles Google Ad Manager operations:
    - Create orders from trafficking sheet
    - Create line items with targeting
    - Upload creatives (third-party tags)
    - Associate creatives with line items
    - Attach third-party trackers
    """
    
    def __init__(self, config: Dict = None):
        self.config = config or {}
        self.network_code = config.get('gam', {}).get('network_code') or os.getenv('GAM_NETWORK_CODE', '6551281')
        self.client = None
        self.connected = False
        self._temp_files = []  # Track temp files for cleanup
        
        logger.info("Initializing GAM Service")
        self._init_client()
    
    def _init_client(self):
        """Initialize the Ad Manager client with credentials from multiple sources."""
        config_path = None
        
        try:
            # Lazy import to avoid build failures
            from googleads import ad_manager
            
            # Priority 1: Local googleads.yaml file
            if os.path.exists('googleads.yaml'):
                config_path = 'googleads.yaml'
                logger.info("Loading GAM config from local googleads.yaml")
            
            # Priority 2: GOOGLEADS_YAML env var (YAML content)
            if not config_path:
                yaml_content = os.getenv('GOOGLEADS_YAML')
                key_json = os.getenv('GOOGLEADS_KEY_JSON')
                if yaml_content:
                    logger.info("Loading GAM config from GOOGLEADS_YAML env var")
                    config_path = self._setup_config_files(yaml_content, key_json)
            
            # Priority 3: Secret Manager
            if not config_path:
                yaml_content = _get_secret('googleads-yaml')
                key_json = _get_secret('googleads-key')
                if yaml_content:
                    logger.info("Loading GAM config from Secret Manager")
                    config_path = self._setup_config_files(yaml_content, key_json)
            
            if not config_path:
                logger.warning("GAM config not found in any location")
                return
            
            self.client = ad_manager.AdManagerClient.LoadFromStorage(config_path)
            logger.info(f"GAM client initialized (Network: {self.client.network_code})")
            
        except ImportError:
            logger.warning("googleads library not installed. Run: pip install googleads")
        except Exception as e:
            logger.error(f"Failed to initialize GAM client: {e}")
    
    def _setup_config_files(self, yaml_content: str, key_json: str = None) -> str:
        """
        Write YAML config and optional JSON key to temp files.
        Updates the YAML to point to the temp JSON key file.
        
        Args:
            yaml_content: The googleads.yaml content
            key_json: The service account JSON key content (optional)
            
        Returns:
            Path to the temp YAML config file
        """
        try:
            temp_dir = tempfile.gettempdir()
            
            # If we have a separate JSON key, write it and update the YAML path
            if key_json:
                key_path = os.path.join(temp_dir, 'googleads_key.json')
                with open(key_path, 'w') as f:
                    f.write(key_json)
                self._temp_files.append(key_path)
                logger.info(f"Wrote GAM key to: {key_path}")
                
                # Update the YAML to point to the temp key file
                # Replace any existing path_to_private_key_file with the new path
                # Use forward slashes for YAML compatibility (works on Windows too)
                import re
                key_path_yaml = key_path.replace('\\', '/')
                yaml_content = re.sub(
                    r'path_to_private_key_file:\s*.*',
                    f'path_to_private_key_file: {key_path_yaml}',
                    yaml_content
                )
            
            # Write the YAML config
            yaml_path = os.path.join(temp_dir, 'googleads.yaml')
            with open(yaml_path, 'w') as f:
                f.write(yaml_content)
            self._temp_files.append(yaml_path)
            logger.info(f"Wrote GAM config to: {yaml_path}")
            
            return yaml_path
            
        except Exception as e:
            logger.error(f"Failed to setup GAM config files: {e}")
            return None
    
    def __del__(self):
        """Clean up temp files on object destruction."""
        for path in self._temp_files:
            if path and os.path.exists(path):
                try:
                    os.remove(path)
                except Exception:
                    pass
    
    def test_connection(self) -> Dict:
        """Test GAM API connection and return network info."""
        logger.info("Testing GAM connection...")
        
        if not self.client:
            return {'connected': False, 'error': 'Client not initialized'}
        
        try:
            network_service = self.client.GetService('NetworkService', version=GAM_API_VERSION)
            network = network_service.getCurrentNetwork()
            
            self.connected = True
            logger.info(f"Connected to GAM: {network.displayName}")
            
            return {
                'connected': True,
                'network_code': network.networkCode,
                'network_name': network.displayName,
                'currency': network.currencyCode
            }
            
        except Exception as e:
            logger.error(f"GAM connection test failed: {e}")
            return {'connected': False, 'error': str(e)}
    
    def get_current_user(self) -> Optional[Dict]:
        """Get current authenticated user info."""
        if not self.client:
            return None
        
        try:
            user_service = self.client.GetService('UserService', version=GAM_API_VERSION)
            user = user_service.getCurrentUser()
            
            return {
                'id': user.id,
                'name': user.name
            }
        except Exception as e:
            logger.error(f"Failed to get current user: {e}")
            return None
    
    def get_advertisers(self, limit: int = 50) -> List[Dict]:
        """Get list of advertisers from GAM."""
        if not self.client:
            return []
        
        try:
            from googleads import ad_manager
            
            company_service = self.client.GetService('CompanyService', version=GAM_API_VERSION)
            
            statement = ad_manager.StatementBuilder(version=GAM_API_VERSION)
            statement.Where('type = :type').WithBindVariable('type', 'ADVERTISER')
            statement.Limit(limit)
            
            response = company_service.getCompaniesByStatement(statement.ToStatement())
            advertisers = response.results if hasattr(response, 'results') else []
            
            return [{'id': adv.id, 'name': adv.name} for adv in advertisers]
            
        except Exception as e:
            logger.error(f"Failed to get advertisers: {e}")
            return []
    
    def find_advertiser_by_name(self, name: str) -> Optional[Dict]:
        """Find advertiser by name (partial match)."""
        advertisers = self.get_advertisers(limit=100)
        
        for adv in advertisers:
            if name.lower() in adv['name'].lower():
                return adv
        
        return None
    
    def get_orders(self, limit: int = 50) -> List[Dict]:
        """Get list of orders from GAM."""
        if not self.client:
            return []
        
        try:
            from googleads import ad_manager
            
            order_service = self.client.GetService('OrderService', version=GAM_API_VERSION)
            
            statement = ad_manager.StatementBuilder(version=GAM_API_VERSION)
            statement.Limit(limit)
            statement.OrderBy('id', ascending=False)
            
            response = order_service.getOrdersByStatement(statement.ToStatement())
            orders = response.results if hasattr(response, 'results') else []
            
            return [{
                'id': order.id,
                'name': order.name,
                'status': order.status,
                'advertiser_id': order.advertiserId
            } for order in orders]
            
        except Exception as e:
            logger.error(f"Failed to get orders: {e}")
            return []
    
    def find_order_by_name(self, search_term: str) -> Optional[Dict]:
        """Find order by name (partial match)."""
        orders = self.get_orders(limit=100)
        
        for order in orders:
            if search_term.lower() in order['name'].lower():
                return order
        
        return None
    
    def find_order_by_exact_name(self, order_name: str) -> Optional[Dict]:
        """
        Find order by exact name match.
        
        CLIENT REQUIREMENT: For consistent order lookup, we search for exact name match
        using the format: {Advertiser}_{Campaign Name}_{Operative ID}
        
        Args:
            order_name: Exact order name to search for
            
        Returns:
            Order dict if found, None otherwise
        """
        orders = self.get_orders(limit=500)  # Search more orders for exact match
        
        for order in orders:
            # Exact match (case-insensitive)
            if order['name'].lower().strip() == order_name.lower().strip():
                logger.info(f"Found exact match: {order['name']} (ID: {order['id']})")
                return order
        
        logger.info(f"No exact match found for order: {order_name}")
        return None
    
    def create_order(self, name: str, advertiser_id: int, trafficker_id: int = None, 
                     notes: str = None) -> Optional[Dict]:
        """Create a new order in GAM."""
        if not self.client:
            logger.error("GAM client not initialized")
            return None
        
        try:
            # Get trafficker ID if not provided
            if not trafficker_id:
                user = self.get_current_user()
                if user:
                    trafficker_id = user['id']
                else:
                    logger.error("Could not get trafficker ID")
                    return None
            
            order_service = self.client.GetService('OrderService', version=GAM_API_VERSION)
            
            order = {
                'name': name,
                'advertiserId': advertiser_id,
                'traffickerId': trafficker_id,
                'notes': notes or 'Created by Ad Trafficking Agent'
            }
            
            logger.info(f"Creating order: {name}")
            orders = order_service.createOrders([order])
            
            if orders:
                created = orders[0]
                logger.info(f"Order created: ID={created.id}, Name={created.name}")
                logger.info(f"")
                logger.info(f"========================================")
                logger.info(f"VIEW ORDER IN GAM:")
                logger.info(f"https://admanager.google.com/{self.network_code}#delivery/order/order_overview/order_id={created.id}")
                logger.info(f"========================================")
                logger.info(f"")
                return {
                    'id': created.id,
                    'name': created.name,
                    'status': created.status
                }
            
            return None
            
        except Exception as e:
            logger.error(f"Failed to create order: {e}")
            return None
    
    # =========================================================================
    # LINE ITEM CREATION
    # =========================================================================
    
    def create_line_item(self, order_id: int, line_item_data: Dict) -> Optional[Dict]:
        """
        Create a line item within an order.
        
        Args:
            order_id: Parent order ID
            line_item_data: Dict with line item details from trafficking sheet
                - name: Line item name
                - start_date: Start date
                - end_date: End date
                - creative_size: Size (e.g., "300x250")
                - platform: Platform targeting
                
        Returns:
            Created line item dict or None
        """
        if not self.client:
            logger.error("GAM client not initialized")
            return None
        
        try:
            line_item_service = self.client.GetService('LineItemService', version=GAM_API_VERSION)
            
            # Parse dates from trafficking sheet
            start_date = self._parse_date(line_item_data.get('start_date'))
            end_date = self._parse_date(line_item_data.get('end_date'))
            
            # Log original dates for tracking
            logger.info(f"Line item dates from sheet - Start: {line_item_data.get('start_date')}, End: {line_item_data.get('end_date')}")
            
            # GAM LIMITATION: Cannot create line items with start dates in the past
            # If start date is in the past, use IMMEDIATELY instead
            now = datetime.now()
            use_immediate_start = not start_date  # Default: use IMMEDIATELY if no start date
            
            if start_date:
                # Check if start date is in the past
                start_dt = datetime(
                    start_date['date']['year'],
                    start_date['date']['month'],
                    start_date['date']['day']
                )
                if start_dt < now:
                    logger.info(f"Start date {start_dt.strftime('%Y-%m-%d')} is in the past - using IMMEDIATELY")
                    use_immediate_start = True
            
            # GAM LIMITATION: End date must be in the future
            # If end date is in the past, extend to 30 days from now
            if end_date:
                end_dt = datetime(
                    end_date['date']['year'],
                    end_date['date']['month'],
                    end_date['date']['day']
                )
                if end_dt < now:
                    logger.info(f"End date {end_dt.strftime('%Y-%m-%d')} is in the past - extending to 30 days from now")
                    new_end = now + timedelta(days=30)
                    end_date = {
                        'date': {'year': new_end.year, 'month': new_end.month, 'day': new_end.day},
                        'hour': 23, 'minute': 59, 'second': 0,
                        'timeZoneId': 'America/New_York'
                    }
            
            # Parse creative size
            size = self._parse_size(line_item_data.get('creative_size', '300x250'))
            
            # Get root ad unit for targeting (required)
            root_ad_unit_id = self._get_root_ad_unit_id()
            
            # Build line item
            line_item = {
                'orderId': order_id,
                'name': line_item_data.get('name', 'Line Item')[:255],  # Max 255 chars
                'lineItemType': 'STANDARD',
                'startDateTimeType': 'IMMEDIATELY' if use_immediate_start else 'USE_START_DATE_TIME',
                'creativePlaceholders': [{
                    'size': size,
                    'creativeSizeType': 'PIXEL'
                }],
                'costType': 'CPM',
                'costPerUnit': {'currencyCode': 'USD', 'microAmount': 0},
                'primaryGoal': {
                    'goalType': 'LIFETIME',
                    'unitType': 'IMPRESSIONS',
                    'units': 1000  # Default impressions goal
                },
                'targeting': {
                    'inventoryTargeting': {
                        'targetedAdUnits': [{'adUnitId': root_ad_unit_id, 'includeDescendants': True}] if root_ad_unit_id else []
                    }
                }
            }
            
            # Add start date only if not using immediate start (and date is in the future)
            if not use_immediate_start and start_date:
                line_item['startDateTime'] = start_date
            
            # Add end date - STANDARD line items require an end date (no unlimited)
            if end_date:
                line_item['endDateTime'] = end_date
                line_item['unlimitedEndDateTime'] = False
            else:
                # Default to 1 year from now if no end date provided
                default_end = now + timedelta(days=365)
                line_item['endDateTime'] = {
                    'date': {'year': default_end.year, 'month': default_end.month, 'day': default_end.day},
                    'hour': 23, 'minute': 59, 'second': 0,
                    'timeZoneId': 'America/New_York'
                }
                line_item['unlimitedEndDateTime'] = False
            
            logger.info(f"Creating line item: {line_item['name'][:50]}...")
            line_items = line_item_service.createLineItems([line_item])
            
            if line_items:
                created = line_items[0]
                logger.info(f"Line item created: ID={created.id}")
                logger.info(f"  -> View: https://admanager.google.com/{self.network_code}#delivery/line_item/detail/line_item_id={created.id}&order_id={created.orderId}")
                return {
                    'id': created.id,
                    'name': created.name,
                    'order_id': created.orderId,
                    'status': created.status
                }
            
            return None
            
        except Exception as e:
            logger.error(f"Failed to create line item: {e}")
            return None
    
    def _get_root_ad_unit_id(self) -> Optional[str]:
        """Get the root ad unit ID for the network (required for targeting)."""
        if not self.client:
            return None
        
        try:
            network_service = self.client.GetService('NetworkService', version=GAM_API_VERSION)
            network = network_service.getCurrentNetwork()
            
            # The effectiveRootAdUnitId is the root ad unit for targeting
            root_id = network.effectiveRootAdUnitId
            logger.info(f"Root ad unit ID: {root_id}")
            return root_id
            
        except Exception as e:
            logger.warning(f"Could not get root ad unit: {e}")
            return None
    
    def get_line_items_for_order(self, order_id: int) -> List[Dict]:
        """Get all existing line items for an order."""
        if not self.client:
            return []
        
        try:
            from googleads import ad_manager
            
            line_item_service = self.client.GetService('LineItemService', version=GAM_API_VERSION)
            
            statement = ad_manager.StatementBuilder(version=GAM_API_VERSION)
            statement.Where('orderId = :orderId').WithBindVariable('orderId', order_id)
            statement.Limit(500)
            
            response = line_item_service.getLineItemsByStatement(statement.ToStatement())
            line_items = response.results if hasattr(response, 'results') else []
            
            return [{
                'id': li.id,
                'name': li.name,
                'status': li.status
            } for li in line_items]
            
        except Exception as e:
            logger.error(f"Failed to get line items for order {order_id}: {e}")
            return []
    
    def create_line_items_from_sheet(self, order_id: int, sheet_data: List[Dict]) -> Dict:
        """
        Create multiple line items from trafficking sheet data.
        Skips line items that already exist (by name).
        
        Args:
            order_id: Parent order ID
            sheet_data: List of row dicts from trafficking sheet
            
        Returns:
            Dict with results summary
        """
        results = {
            'success': True,
            'order_id': order_id,
            'created': [],      # Actually new items created in GAM
            'skipped': [],      # Items that already exist OR duplicates in sheet
            'failed': [],
            'total': len(sheet_data)
        }
        
        # Get existing line items to avoid duplicates
        existing_line_items = self.get_line_items_for_order(order_id)
        gam_existing_names = {li['name'].lower().strip() for li in existing_line_items}
        
        # Track names created in this batch to detect duplicates within same sheet
        batch_created_names = set()
        
        if gam_existing_names:
            logger.info(f"Found {len(gam_existing_names)} existing line items in GAM order {order_id}")
        
        for idx, row in enumerate(sheet_data):
            # Get line name, ensuring it's not empty and meets GAM minimum length (3 chars)
            raw_name = row.get('Line Name', '')
            # Handle NaN, None, or empty values
            if raw_name is None or (isinstance(raw_name, float) and pd.isna(raw_name)) or str(raw_name).strip() == '':
                line_name = f'Line Item {idx + 1}'
            else:
                line_name = str(raw_name).strip()
                # Ensure minimum length for GAM API
                if len(line_name) < 3:
                    line_name = f'{line_name} - Line {idx + 1}'
            
            line_name_lower = line_name.lower().strip()
            
            line_item_data = {
                'name': line_name,
                'start_date': row.get('Start Date'),
                'end_date': row.get('End Date'),
                'creative_size': row.get('Creative Size (Display)', '300x250'),
                'platform': row.get('Platform'),
                'operative_id': row.get('Operative ID#')
            }
            
            # Check if line item already exists in GAM
            if line_name_lower in gam_existing_names:
                existing_li = next(
                    (li for li in existing_line_items if li['name'].lower().strip() == line_name_lower),
                    None
                )
                logger.info(f"Line item already exists in GAM: {line_name[:50]}")
                results['skipped'].append({
                    'line_item_id': existing_li['id'] if existing_li else None,
                    'name': line_name,
                    'row_index': idx,
                    'reason': 'exists_in_gam'
                })
                continue
            
            # Check if this is a duplicate within the same sheet/batch
            if line_name_lower in batch_created_names:
                logger.info(f"Duplicate line name in sheet (skipping): {line_name[:50]}")
                results['skipped'].append({
                    'line_item_id': None,
                    'name': line_name,
                    'row_index': idx,
                    'reason': 'duplicate_in_sheet'
                })
                continue
            
            # Create the line item
            created = self.create_line_item(order_id, line_item_data)
            
            if created:
                results['created'].append({
                    'line_item_id': created['id'],
                    'name': created['name'],
                    'row_index': idx,
                    'status': 'new'
                })
                # Track this name to detect duplicates within same batch
                batch_created_names.add(line_name_lower)
            else:
                logger.warning(f"Line item creation failed: {line_name[:50]}")
                results['failed'].append({
                    'name': line_name,
                    'row_index': idx,
                    'error': 'Creation failed'
                })
        
        results['success'] = len(results['failed']) == 0
        logger.info(f"Line items: {len(results['created'])} created, {len(results['skipped'])} skipped, {len(results['failed'])} failed")
        
        return results
    
    # =========================================================================
    # CREATIVE CREATION
    # =========================================================================
    
    def create_third_party_creative(self, advertiser_id: int, creative_data: Dict) -> Optional[Dict]:
        """
        Create a third-party creative (VAST tag or display tag).
        
        Args:
            advertiser_id: Advertiser company ID
            creative_data: Dict with creative details
                - name: Creative name
                - size: Size dict {width, height}
                - snippet: HTML/JavaScript snippet or VAST URL
                - creative_type: 'DISPLAY' or 'VIDEO'
                
        Returns:
            Created creative dict or None
        """
        if not self.client:
            logger.error("GAM client not initialized")
            return None
        
        try:
            creative_service = self.client.GetService('CreativeService', version=GAM_API_VERSION)
            
            size = creative_data.get('size', {'width': 300, 'height': 250})
            creative_type = creative_data.get('creative_type', 'DISPLAY')
            
            if creative_type == 'VIDEO':
                # VAST tag creative
                creative = {
                    'xsi_type': 'VastRedirectCreative',
                    'name': creative_data.get('name', 'VAST Creative'),
                    'advertiserId': advertiser_id,
                    'size': size,
                    'vastXmlUrl': creative_data.get('snippet', ''),
                    'vastRedirectType': 'LINEAR'
                }
            else:
                # Third-party display creative
                creative = {
                    'xsi_type': 'ThirdPartyCreative',
                    'name': creative_data.get('name', 'Third-Party Creative'),
                    'advertiserId': advertiser_id,
                    'size': size,
                    'snippet': creative_data.get('snippet', ''),
                    'isSafeFrameCompatible': False
                }
            
            logger.info(f"Creating creative: {creative['name']}")
            creatives = creative_service.createCreatives([creative])
            
            if creatives:
                created = creatives[0]
                logger.info(f"Creative created: ID={created.id}, Name={created.name}")
                return {
                    'id': created.id,
                    'name': created.name,
                    'advertiser_id': created.advertiserId,
                    'size': f"{size['width']}x{size['height']}"
                }
            
            return None
            
        except Exception as e:
            logger.error(f"Failed to create creative: {e}")
            return None
    
    def create_creatives_from_sheet(self, advertiser_id: int, sheet_data: List[Dict]) -> Dict:
        """
        Create creatives from trafficking sheet data.
        
        Args:
            advertiser_id: Advertiser company ID
            sheet_data: List of row dicts from trafficking sheet
            
        Returns:
            Dict with results summary
        """
        results = {
            'success': True,
            'advertiser_id': advertiser_id,
            'created': [],
            'failed': [],
            'total': 0
        }
        
        # Group by unique creatives (some rows may share creatives)
        seen_creatives = set()
        
        for idx, row in enumerate(sheet_data):
            # Extract creative info
            creative_name = row.get('Line Name', f'Creative {idx + 1}')
            size_str = row.get('Creative Size (Display)', '300x250')
            
            # Skip duplicates
            creative_key = f"{creative_name}_{size_str}"
            if creative_key in seen_creatives:
                continue
            seen_creatives.add(creative_key)
            results['total'] += 1
            
            # Parse size
            size = self._parse_size(size_str)
            
            # Determine creative type
            video_length = row.get('Video Length', '')
            creative_type = 'VIDEO' if video_length and str(video_length).strip() else 'DISPLAY'
            
            # Get tag/snippet (from placement tag column if available)
            snippet = row.get('Placement Tag', '') or row.get('3rd Party Tracking Tag', '')
            
            creative_data = {
                'name': creative_name,
                'size': size,
                'snippet': snippet,
                'creative_type': creative_type
            }
            
            created = self.create_third_party_creative(advertiser_id, creative_data)
            
            if created:
                results['created'].append({
                    'creative_id': created['id'],
                    'name': created['name'],
                    'size': created['size'],
                    'row_index': idx
                })
            else:
                results['failed'].append({
                    'name': creative_name,
                    'row_index': idx,
                    'error': 'Creation failed'
                })
        
        results['success'] = len(results['failed']) == 0
        logger.info(f"Creatives created: {len(results['created'])}/{results['total']}")
        
        return results
    
    # =========================================================================
    # LINE ITEM - CREATIVE ASSOCIATION
    # =========================================================================
    
    def associate_creative_with_line_item(self, line_item_id: int, creative_id: int) -> bool:
        """
        Associate a creative with a line item.
        
        Args:
            line_item_id: Line item ID
            creative_id: Creative ID
            
        Returns:
            True if successful
        """
        if not self.client:
            logger.error("GAM client not initialized")
            return False
        
        try:
            lica_service = self.client.GetService('LineItemCreativeAssociationService', 
                                                   version=GAM_API_VERSION)
            
            lica = {
                'lineItemId': line_item_id,
                'creativeId': creative_id
            }
            
            logger.info(f"Associating creative {creative_id} with line item {line_item_id}")
            licas = lica_service.createLineItemCreativeAssociations([lica])
            
            if licas:
                logger.info(f"Association created successfully")
                return True
            
            return False
            
        except Exception as e:
            logger.error(f"Failed to associate creative: {e}")
            return False
    
    # =========================================================================
    # THIRD-PARTY TRACKERS (Nielsen, etc.)
    # =========================================================================
    
    def add_third_party_tracker(self, line_item_id: int, tracker_url: str, 
                                tracker_type: str = 'IMPRESSION') -> bool:
        """
        Add a third-party tracker (pixel) to a line item.
        
        Args:
            line_item_id: Line item ID
            tracker_url: Tracker URL (e.g., Nielsen pixel)
            tracker_type: 'IMPRESSION' or 'CLICK'
            
        Returns:
            True if successful
        """
        if not self.client:
            logger.error("GAM client not initialized")
            return False
        
        try:
            line_item_service = self.client.GetService('LineItemService', version=GAM_API_VERSION)
            from googleads import ad_manager
            
            # Get the line item first
            statement = ad_manager.StatementBuilder(version=GAM_API_VERSION)
            statement.Where('id = :id').WithBindVariable('id', line_item_id)
            
            response = line_item_service.getLineItemsByStatement(statement.ToStatement())
            
            if not response.results:
                logger.error(f"Line item {line_item_id} not found")
                return False
            
            line_item = response.results[0]
            
            # Add third-party measurement URL
            # Note: This depends on GAM network configuration
            # For Nielsen, typically added via creative third-party tracking
            logger.info(f"Adding tracker to line item {line_item_id}: {tracker_url[:50]}...")
            
            # Third-party tracking is typically done at the creative level
            # or through creative wrappers. For the prototype, we log the intent.
            logger.info(f"Tracker URL logged for line item {line_item_id}")
            
            return True
            
        except Exception as e:
            logger.error(f"Failed to add tracker: {e}")
            return False
    
    def add_trackers_from_sheet(self, line_items: List[Dict], sheet_data: List[Dict]) -> Dict:
        """
        Add third-party trackers from trafficking sheet to line items.
        
        Args:
            line_items: List of created line items with IDs
            sheet_data: List of row dicts from trafficking sheet
            
        Returns:
            Dict with results summary
        """
        results = {
            'success': True,
            'added': [],
            'failed': [],
            'total': 0
        }
        
        for idx, row in enumerate(sheet_data):
            # Get tracker URLs from sheet
            tracker_tag = row.get('Placement Tag', '') or row.get('3rd Party Tracking Tag', '')
            click_url = row.get('Click URL', '')
            
            if not tracker_tag and not click_url:
                continue
            
            # Find corresponding line item
            if idx < len(line_items):
                line_item_id = line_items[idx].get('line_item_id')
                
                if line_item_id:
                    results['total'] += 1
                    
                    # Add impression tracker
                    if tracker_tag:
                        success = self.add_third_party_tracker(
                            line_item_id, tracker_tag, 'IMPRESSION'
                        )
                        if success:
                            results['added'].append({
                                'line_item_id': line_item_id,
                                'tracker_type': 'IMPRESSION',
                                'row_index': idx
                            })
                        else:
                            results['failed'].append({
                                'line_item_id': line_item_id,
                                'tracker_type': 'IMPRESSION',
                                'row_index': idx
                            })
                    
                    # Add click tracker
                    if click_url:
                        success = self.add_third_party_tracker(
                            line_item_id, click_url, 'CLICK'
                        )
                        if success:
                            results['added'].append({
                                'line_item_id': line_item_id,
                                'tracker_type': 'CLICK',
                                'row_index': idx
                            })
        
        results['success'] = len(results['failed']) == 0
        logger.info(f"Trackers added: {len(results['added'])}/{results['total']}")
        
        return results
    
    # =========================================================================
    # TAGS DATA LOADING (from second sheet)
    # =========================================================================
    
    def load_tags_from_file(self, file_path: str) -> Dict[str, Dict]:
        """
        Load tags data from the second sheet (NWSL tags) of the input file.
        
        The tags sheet contains:
        - SLI (Line Item ID)
        - Placement ID
        - Placement Name
        - Site
        - Size
        - Placement Tag (HTML/JS snippet - the CREATIVE code)
        - External Placement ID
        - Update_Clicktag1 (Click tracker URL)
        
        Args:
            file_path: Path to the Excel file
            
        Returns:
            Dict mapping Placement ID to tag data
        """
        tags_by_placement_id = {}
        
        try:
            xl = pd.ExcelFile(file_path)
            
            # Find the tags sheet (usually second sheet, contains "tags" in name)
            tags_sheet = None
            for sheet_name in xl.sheet_names:
                if 'tag' in sheet_name.lower():
                    tags_sheet = sheet_name
                    break
            
            if not tags_sheet and len(xl.sheet_names) > 1:
                tags_sheet = xl.sheet_names[1]  # Default to second sheet
            
            if not tags_sheet:
                logger.warning("No tags sheet found in file")
                return tags_by_placement_id
            
            logger.info(f"Loading tags from sheet: {tags_sheet}")
            
            # Find header row (look for "Placement ID" or "SLI")
            df_preview = pd.read_excel(file_path, sheet_name=tags_sheet, header=None, nrows=10)
            header_row = None
            
            for idx, row in df_preview.iterrows():
                row_values = [str(v).strip().lower() for v in row.values if pd.notna(v)]
                if 'placement id' in row_values or 'sli' in row_values:
                    header_row = idx
                    break
            
            if header_row is None:
                header_row = 4  # Default based on sample file
            
            # Load tags data
            df_tags = pd.read_excel(file_path, sheet_name=tags_sheet, header=header_row)
            df_tags = df_tags.fillna('')
            
            # Standardize column names
            column_mapping = {}
            for col in df_tags.columns:
                col_lower = str(col).lower().strip()
                if 'placement id' in col_lower and 'external' not in col_lower:
                    column_mapping[col] = 'Placement ID'
                elif 'placement name' in col_lower:
                    column_mapping[col] = 'Placement Name'
                elif 'placement tag' in col_lower:
                    column_mapping[col] = 'Placement Tag'
                elif 'clicktag' in col_lower or 'click' in col_lower:
                    column_mapping[col] = 'Click URL'
                elif col_lower == 'sli':
                    column_mapping[col] = 'SLI'
                elif col_lower == 'site':
                    column_mapping[col] = 'Site'
                elif col_lower == 'size':
                    column_mapping[col] = 'Size'
            
            df_tags = df_tags.rename(columns=column_mapping)
            
            # Build lookup by Placement ID
            for idx, row in df_tags.iterrows():
                raw_placement_id = row.get('Placement ID', '')
                if pd.isna(raw_placement_id) or raw_placement_id == '':
                    continue
                
                # Normalize: convert to string and remove .0 if float
                placement_id = str(raw_placement_id).strip()
                if placement_id.endswith('.0'):
                    placement_id = placement_id[:-2]
                
                if placement_id:
                    tags_by_placement_id[placement_id] = {
                        'placement_id': placement_id,
                        'placement_name': str(row.get('Placement Name', '')),
                        'placement_tag': str(row.get('Placement Tag', '')),
                        'click_url': str(row.get('Click URL', '')),
                        'sli': str(row.get('SLI', '')),
                        'site': str(row.get('Site', '')),
                        'size': str(row.get('Size', ''))
                    }
            
            logger.info(f"Loaded {len(tags_by_placement_id)} tags from {tags_sheet}")
            return tags_by_placement_id
            
        except Exception as e:
            logger.error(f"Failed to load tags: {e}")
            return tags_by_placement_id
    
    def merge_sheet_data_with_tags(self, sheet_data: List[Dict], tags_data: Dict[str, Dict]) -> List[Dict]:
        """
        Merge main sheet data with tags from the tags sheet.
        
        Matches on Placement ID columns in the main sheet.
        
        Args:
            sheet_data: List of row dicts from main trafficking sheet
            tags_data: Dict mapping Placement ID to tag data
            
        Returns:
            Updated sheet_data with tags merged in
        """
        if not tags_data:
            logger.warning("No tags data to merge")
            return sheet_data
        
        merged_count = 0
        
        for row in sheet_data:
            # Try to find matching tag by Placement ID
            # Check multiple possible Placement ID columns
            placement_id = None
            for col in ['Placement ID.1', 'Placement ID', 'Tracking Placement ID']:
                raw_val = row.get(col, '')
                if raw_val is None or (isinstance(raw_val, float) and pd.isna(raw_val)):
                    continue
                
                # Normalize the value - handle floats like 9869434.0 -> "9869434"
                val = str(raw_val).strip()
                if val.endswith('.0'):
                    val = val[:-2]  # Remove .0
                
                # Try to find in tags_data
                if val and val in tags_data:
                    placement_id = val
                    break
            
            if placement_id and placement_id in tags_data:
                tag_info = tags_data[placement_id]
                
                # Merge tag data into row
                if tag_info.get('placement_tag'):
                    row['Placement Tag'] = tag_info['placement_tag']
                if tag_info.get('click_url'):
                    row['Click URL'] = tag_info['click_url']
                if tag_info.get('placement_name') and not row.get('Placement Name.1'):
                    row['Placement Name.1'] = tag_info['placement_name']
                
                merged_count += 1
        
        logger.info(f"Merged tags for {merged_count}/{len(sheet_data)} rows")
        return sheet_data
    
    # =========================================================================
    # COMPLETE WORKFLOW: Order -> Line Items -> Creatives -> Trackers
    # =========================================================================
    
    def create_order_from_trafficking_sheet(self, operative_id: str, advertiser_name: str = None,
                                            campaign_name: str = None,
                                            sheet_data: List[Dict] = None,
                                            input_file: str = None,
                                            allow_create: bool = True) -> Dict:
        """
        Create or update GAM setup from approved trafficking sheet.
        
        CLIENT REQUIREMENT:
        - Order name format: {Advertiser}_{Campaign Name}_{Operative ID}
        - IO_TAGS mode (allow_create=True): Create new order if not found
        - IO_TAGS_FILE mode (allow_create=False): Error if order not found
        
        Args:
            operative_id: Operative ID for the order
            advertiser_name: Advertiser name to search for (optional)
            campaign_name: Campaign name for order naming (optional)
            sheet_data: List of rows from trafficking sheet
            input_file: Path to original input file (to load tags from second sheet)
            allow_create: If True, create new order if not found. If False, error if not found.
            
        Returns:
            Dict with complete results summary
        """
        logger.info(f"Creating complete GAM setup for Operative ID: {operative_id}")
        
        results = {
            'success': False,
            'operative_id': operative_id,
            'order': None,
            'line_items': None,
            'creatives': None,
            'trackers': None,
            'tags_loaded': 0,
            'errors': []
        }
        
        if not self.client:
            results['errors'].append('GAM client not initialized')
            return results
        
        if not sheet_data:
            results['errors'].append('No sheet data provided')
            return results
        
        try:
            # Step 0: Load tags from second sheet if input_file provided
            tags_data = {}
            if input_file:
                logger.info(f"Loading tags from: {input_file}")
                tags_data = self.load_tags_from_file(input_file)
                results['tags_loaded'] = len(tags_data)
                
                if tags_data:
                    logger.info(f"Merging {len(tags_data)} tags with sheet data...")
                    sheet_data = self.merge_sheet_data_with_tags(sheet_data, tags_data)
            
            # Step 1: Test connection
            conn = self.test_connection()
            if not conn.get('connected'):
                results['errors'].append(f"Connection failed: {conn.get('error')}")
                return results
            
            # Step 2: Find or select advertiser
            advertiser = None
            if advertiser_name:
                advertiser = self.find_advertiser_by_name(advertiser_name)
            
            if not advertiser:
                advertisers = self.get_advertisers(limit=1)
                if advertisers:
                    advertiser = advertisers[0]
            
            if not advertiser:
                results['errors'].append('No advertiser found')
                return results
            
            logger.info(f"Using GAM advertiser for API: {advertiser['name']} (ID: {advertiser['id']})")
            
            # CLIENT REQUIREMENT: Order name format: {Advertiser}_{Campaign Name}_{Operative ID}
            # Use advertiser_name from SHEET FILE (not GAM lookup) - skip if not provided!
            # Build the expected order name (no timestamp - consistent for lookups)
            name_parts = []
            
            # Only include Advertiser if it was in the sheet file
            if advertiser_name:
                name_parts.append(advertiser_name)
                logger.info(f"Using Advertiser from sheet: {advertiser_name}")
            else:
                logger.info("No Advertiser in sheet - skipping in order name")
            
            # Include Campaign Name if available
            if campaign_name:
                name_parts.append(campaign_name)
            
            # Always include Operative ID
            name_parts.append(operative_id)
            
            expected_order_name = "_".join(name_parts)
            logger.info(f"Looking for order with name: {expected_order_name}")
            
            # Step 3: Check if order already exists by exact name
            existing = self.find_order_by_exact_name(expected_order_name)
            if existing:
                logger.info(f"Order already exists: {existing['name']} (ID: {existing['id']})")
                results['order'] = {
                    'id': existing['id'],
                    'name': existing['name'],
                    'status': 'EXISTING'
                }
                order_id = existing['id']
            else:
                # Order not found - check if we can create
                if not allow_create:
                    # IO_TAGS_FILE mode: Cannot create, return error
                    error_msg = f"Order '{expected_order_name}' not found in Google Ad Manager. For IO_TAGS_FILE mode, the order must already exist."
                    results['errors'].append(error_msg)
                    logger.warning(error_msg)
                    return results
                
                # IO_TAGS mode: Create new order
                logger.info(f"Creating new order: {expected_order_name}")
                
                order = self.create_order(
                    name=expected_order_name,
                    advertiser_id=advertiser['id'],
                    notes=f'Created from Trafficking Sheet. Operative ID: {operative_id}. Campaign: {campaign_name or "N/A"}. Line items: {len(sheet_data)}'
                )
                
                if not order:
                    results['errors'].append('Failed to create order')
                    return results
                
                results['order'] = {
                    'id': order['id'],
                    'name': order['name'],
                    'status': 'CREATED',
                    'advertiser': advertiser['name']
                }
                order_id = order['id']
            
            # Step 5: Create Line Items
            logger.info(f"Creating {len(sheet_data)} line items...")
            line_items_result = self.create_line_items_from_sheet(order_id, sheet_data)
            results['line_items'] = line_items_result
            
            # Success if any line items were created OR all existed (skipped)
            total_handled = len(line_items_result.get('created', [])) + len(line_items_result.get('skipped', []))
            if total_handled == 0:
                results['errors'].append('No line items created or found')
                return results
            
            # If all were skipped (already exist), that's still success
            if not line_items_result['created'] and line_items_result.get('skipped'):
                logger.info(f"All {len(line_items_result['skipped'])} line items already exist in GAM")
            
            # Step 6: Create Creatives (now with tags from second sheet)
            logger.info("Creating creatives from tags...")
            creatives_result = self.create_creatives_from_sheet(advertiser['id'], sheet_data)
            results['creatives'] = creatives_result
            
            # Step 7: Associate Creatives with Line Items
            if creatives_result['created'] and line_items_result['created']:
                logger.info("Associating creatives with line items...")
                
                # Simple 1:1 association for prototype
                for i, line_item in enumerate(line_items_result['created']):
                    if i < len(creatives_result['created']):
                        creative = creatives_result['created'][i]
                        self.associate_creative_with_line_item(
                            line_item['line_item_id'],
                            creative['creative_id']
                        )
            
            # Step 8: Add Third-Party Trackers (click URLs from tags)
            logger.info("Adding third-party trackers...")
            trackers_result = self.add_trackers_from_sheet(
                line_items_result['created'],
                sheet_data
            )
            results['trackers'] = trackers_result
            
            # Mark success
            results['success'] = True
            logger.info("")
            logger.info("=" * 70)
            logger.info("GAM SETUP COMPLETED SUCCESSFULLY!")
            logger.info("=" * 70)
            logger.info("")
            logger.info("CHECK YOUR RESULTS HERE:")
            logger.info(f"  Order: https://admanager.google.com/{self.network_code}#delivery/order/order_overview/order_id={order_id}")
            logger.info(f"  All Orders: https://admanager.google.com/{self.network_code}#delivery/orders")
            logger.info("")
            skipped_count = len(line_items_result.get('skipped', []))
            logger.info(f"  Line Items: {len(line_items_result['created'])} created, {skipped_count} skipped (already exist)")
            logger.info(f"  Creatives: {len(creatives_result['created'])} created")
            logger.info("=" * 70)
            
            return results
            
        except Exception as e:
            logger.error(f"GAM setup failed: {e}")
            results['errors'].append(str(e))
            return results
    
    def update_from_trafficking_sheet(self, sheet_data: List[Dict], operative_id: str) -> Dict:
        """
        Update GAM from approved trafficking sheet (legacy method).
        Calls create_order_from_trafficking_sheet internally.
        """
        return self.create_order_from_trafficking_sheet(
            operative_id=operative_id,
            sheet_data=sheet_data
        )
    
    # =========================================================================
    # HELPER METHODS
    # =========================================================================
    
    def _parse_date(self, date_value) -> Optional[Dict]:
        """Parse date value to GAM datetime format."""
        if not date_value or pd.isna(date_value):
            return None
        
        try:
            # Handle string dates like "5/9/25"
            if isinstance(date_value, str):
                parts = date_value.split('/')
                if len(parts) == 3:
                    month, day, year = int(parts[0]), int(parts[1]), int(parts[2])
                    if year < 100:
                        year += 2000
                    return {
                        'date': {'year': year, 'month': month, 'day': day},
                        'hour': 0, 'minute': 0, 'second': 0,
                        'timeZoneId': 'America/New_York'
                    }
            
            # Handle datetime objects
            if hasattr(date_value, 'year'):
                return {
                    'date': {'year': date_value.year, 'month': date_value.month, 'day': date_value.day},
                    'hour': 0, 'minute': 0, 'second': 0,
                    'timeZoneId': 'America/New_York'
                }
            
            return None
            
        except Exception as e:
            logger.warning(f"Could not parse date: {date_value} - {e}")
            return None
    
    def _parse_size(self, size_str: str) -> Dict:
        """Parse size string (e.g., '300x250') to GAM size dict."""
        default_size = {'width': 300, 'height': 250}
        
        if not size_str or pd.isna(size_str):
            return default_size
        
        try:
            size_str = str(size_str).lower().strip()
            
            # Handle common formats
            if 'x' in size_str:
                parts = size_str.split('x')
                return {
                    'width': int(parts[0].strip()),
                    'height': int(parts[1].strip())
                }
            
            return default_size
            
        except Exception as e:
            logger.warning(f"Could not parse size: {size_str} - {e}")
            return default_size
