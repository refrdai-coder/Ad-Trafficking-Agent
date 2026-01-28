"""
Gmail API integration for monitoring and sending emails.

Supports TWO authentication methods:

1. OAuth 2.0 (for user mailboxes like insertionorders@gmail.com):
   - Secret: 'gmail-credentials' (credentials.json content)
   - Secret: 'gmail-token' (token.json content)

2. Service Account (for domain-wide delegation):
   - Secret: 'gmail-service-account' (service account JSON)
"""
import logging
import os
import json
import base64
import tempfile
from typing import Dict, List, Optional
from googleapiclient.discovery import build
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email import encoders

logger = logging.getLogger(__name__)


def _get_secret(secret_id: str) -> Optional[str]:
    """Helper to get secret from Secret Manager."""
    try:
        from src.utils.secret_manager import get_secret
        return get_secret(secret_id)
    except Exception as e:
        logger.debug(f"Could not load secret {secret_id}: {e}")
        return None


class EmailService:
    """
    Handles email operations:
    - Monitor inbox for IO emails
    - Validate email structure and attachments
    - Send approval requests and notifications
    """
    
    def __init__(self, config: Dict):
        self.config = config
        self.monitor_label = config.get('email', {}).get('monitor_label') or os.getenv('GMAIL_MONITOR_LABEL', 'IO_TAGS')
        self.service = None
        logger.info("Initializing Email Service")
        self._init_client()
    
    def _init_client(self):
        """Initialize Gmail API client with credentials from multiple sources."""
        credentials = None
        
        try:
            # =================================================================
            # METHOD 1: OAuth 2.0 (for user mailboxes)
            # =================================================================
            
            # Try OAuth from environment variables
            token_json = os.getenv('GMAIL_TOKEN_JSON')
            creds_json = os.getenv('GMAIL_CREDENTIALS_JSON')
            
            # Try OAuth from Secret Manager
            if not token_json:
                token_json = _get_secret('gmail-token')
            if not creds_json:
                creds_json = _get_secret('gmail-credentials')
            
            if token_json:
                logger.info("Loading Gmail credentials via OAuth (token.json)")
                from google.oauth2.credentials import Credentials
                from google.auth.transport.requests import Request
                
                token_info = json.loads(token_json)
                credentials = Credentials.from_authorized_user_info(token_info)
                
                # Refresh if expired
                if credentials and credentials.expired and credentials.refresh_token:
                    logger.info("Refreshing expired OAuth token...")
                    credentials.refresh(Request())
                    # Note: In production, you'd want to save the refreshed token back to Secret Manager
            
            # =================================================================
            # METHOD 2: Service Account (for domain-wide delegation)
            # =================================================================
            
            if not credentials:
                # Try service account from environment
                sa_json = os.getenv('GMAIL_SERVICE_ACCOUNT_JSON')
                
                # Try service account from Secret Manager
                if not sa_json:
                    sa_json = _get_secret('gmail-service-account')
                
                # Try file path
                if not sa_json:
                    credentials_path = os.getenv('GOOGLE_APPLICATION_CREDENTIALS')
                    if credentials_path and os.path.exists(credentials_path):
                        with open(credentials_path, 'r') as f:
                            sa_json = f.read()
                
                if sa_json:
                    logger.info("Loading Gmail credentials via Service Account")
                    from google.oauth2 import service_account
                    sa_info = json.loads(sa_json)
                    credentials = service_account.Credentials.from_service_account_info(
                        sa_info,
                        scopes=['https://www.googleapis.com/auth/gmail.readonly',
                               'https://www.googleapis.com/auth/gmail.send']
                    )
            
            # =================================================================
            # Build Gmail service
            # =================================================================
            
            if credentials:
                self.service = build('gmail', 'v1', credentials=credentials)
                logger.info("Gmail API client initialized successfully")
            else:
                logger.warning("Gmail credentials not found, service will run in mock mode")
                
        except Exception as e:
            logger.error(f"Failed to initialize Gmail API: {e}")
            self.service = None
    
    def is_connected(self) -> bool:
        """Check if Gmail service is connected."""
        return self.service is not None
    
    def poll_inbox(self, query: str = None, max_results: int = 10) -> List[Dict]:
        """
        Poll Gmail inbox for new tag emails.
        
        Args:
            query: Optional Gmail search query
            max_results: Maximum number of messages to return
        
        Returns:
            List of email message IDs and metadata
        """
        logger.info(f"Polling inbox for label: {self.monitor_label}")
        
        if not self.service:
            logger.warning("Gmail service not initialized, returning empty list")
            return []
        
        try:
            search_query = query or f'label:{self.monitor_label} has:attachment'
            results = self.service.users().messages().list(
                userId='me',
                q=search_query,
                maxResults=max_results
            ).execute()
            
            messages = results.get('messages', [])
            logger.info(f"Found {len(messages)} messages")
            
            return [{'id': msg['id'], 'threadId': msg['threadId']} for msg in messages]
            
        except Exception as e:
            logger.error(f"Failed to poll inbox: {e}")
            return []
    
    def validate_io_email(self, message_id: str) -> Dict:
        """
        Validate that an email has the required format and attachments.
        
        Args:
            message_id: Gmail message ID
            
        Returns:
            Dict with validation results and attachment info
        """
        logger.info(f"Validating email: {message_id}")
        
        if not self.service:
            return {"valid": False, "attachments": [], "errors": ["Gmail service not initialized"]}
        
        try:
            message = self.service.users().messages().get(
                userId='me', id=message_id, format='full'
            ).execute()
            
            payload = message.get('payload', {})
            headers = payload.get('headers', [])
            
            subject = next((h['value'] for h in headers if h['name'].lower() == 'subject'), '')
            from_header = next((h['value'] for h in headers if h['name'].lower() == 'from'), '')
            attachments = []
            errors = []
            
            # Check for attachments (handle nested parts)
            def find_attachments(parts):
                found = []
                for part in parts:
                    if part.get('filename'):
                        found.append({
                            'filename': part['filename'],
                            'mimeType': part.get('mimeType'),
                            'size': part.get('body', {}).get('size', 0),
                            'attachmentId': part.get('body', {}).get('attachmentId')
                        })
                    if part.get('parts'):
                        found.extend(find_attachments(part['parts']))
                return found
            
            parts = payload.get('parts', [])
            attachments = find_attachments(parts)
            
            if not attachments:
                errors.append("No attachments found in email")
            
            valid = len(errors) == 0
            
            logger.info(f"Email validation result: valid={valid}, attachments={len(attachments)}")
            
            return {
                "valid": valid,
                "subject": subject,
                "from": from_header,
                "attachments": attachments,
                "errors": errors
            }
            
        except Exception as e:
            logger.error(f"Email validation failed: {e}")
            return {
                "valid": False,
                "attachments": [],
                "errors": [str(e)]
            }
    
    def download_attachments(self, message_id: str, output_dir: str) -> List[str]:
        """
        Download email attachments to local storage.
        
        Args:
            message_id: Gmail message ID
            output_dir: Directory to save attachments
            
        Returns:
            List of downloaded file paths
        """
        logger.info(f"Downloading attachments from: {message_id}")
        
        if not self.service:
            logger.error("Gmail service not initialized")
            return []
        
        try:
            os.makedirs(output_dir, exist_ok=True)
            message = self.service.users().messages().get(
                userId='me', id=message_id, format='full'
            ).execute()
            
            downloaded_files = []
            payload = message.get('payload', {})
            
            def download_from_parts(parts):
                files = []
                for part in parts:
                    if part.get('filename'):
                        filename = part['filename']
                        attachment_id = part['body'].get('attachmentId')
                        
                        if attachment_id:
                            attachment = self.service.users().messages().attachments().get(
                                userId='me', messageId=message_id, id=attachment_id
                            ).execute()
                            
                            file_data = base64.urlsafe_b64decode(attachment['data'].encode('UTF-8'))
                            file_path = os.path.join(output_dir, filename)
                            
                            with open(file_path, 'wb') as f:
                                f.write(file_data)
                            
                            files.append(file_path)
                            logger.info(f"Downloaded: {filename}")
                    
                    if part.get('parts'):
                        files.extend(download_from_parts(part['parts']))
                return files
            
            parts = payload.get('parts', [])
            downloaded_files = download_from_parts(parts)
            
            return downloaded_files
            
        except Exception as e:
            logger.error(f"Failed to download attachments: {e}")
            return []
    
    def mark_as_read(self, message_id: str) -> bool:
        """Mark a message as read by removing UNREAD label."""
        if not self.service:
            return False
        
        try:
            self.service.users().messages().modify(
                userId='me',
                id=message_id,
                body={'removeLabelIds': ['UNREAD']}
            ).execute()
            logger.info(f"Marked message {message_id} as read")
            return True
        except Exception as e:
            logger.error(f"Failed to mark message as read: {e}")
            return False
    
    def send_email(self, to: str, subject: str, body: str, attachment_path: str = None) -> Dict:
        """
        Send an email.
        
        Args:
            to: Recipient email address
            subject: Email subject
            body: Email body text
            attachment_path: Optional path to file attachment
            
        Returns:
            Dict with send result
        """
        logger.info(f"Sending email to: {to}")
        
        if not self.service:
            logger.error("Gmail service not initialized")
            return {"success": False, "error": "Gmail service not initialized"}
        
        try:
            message = MIMEMultipart()
            message['to'] = to
            message['subject'] = subject
            message.attach(MIMEText(body, 'plain'))
            
            # Attach file if provided
            if attachment_path and os.path.exists(attachment_path):
                with open(attachment_path, 'rb') as f:
                    part = MIMEBase('application', 'octet-stream')
                    part.set_payload(f.read())
                    encoders.encode_base64(part)
                    part.add_header('Content-Disposition', f'attachment; filename={os.path.basename(attachment_path)}')
                    message.attach(part)
            
            raw_message = base64.urlsafe_b64encode(message.as_bytes()).decode('utf-8')
            result = self.service.users().messages().send(
                userId='me', body={'raw': raw_message}
            ).execute()
            
            logger.info(f"Email sent successfully: {result.get('id')}")
            return {"success": True, "message_id": result.get('id')}
            
        except Exception as e:
            logger.error(f"Failed to send email: {e}")
            return {"success": False, "error": str(e)}
    
    def send_approval_request(self, recipient: str, order_id: str, sheet_path: str = None):
        """
        Send email requesting operator approval.
        
        Args:
            recipient: Email address
            order_id: Order ID for reference
            sheet_path: Path to trafficking sheet file (optional attachment)
        """
        subject = f'Trafficking Sheet Ready for Approval - Order {order_id}'
        body = f"""
Hello,

The trafficking sheet for Order {order_id} has been generated and is ready for your review.

Please reply to this email with "approved" in the body to proceed with pushing to GAM.

Any other response will stop the workflow.

Thank you,
Ad Trafficking Agent
"""
        return self.send_email(recipient, subject, body, sheet_path)
    
    def check_approval_response(self, thread_id: str) -> Optional[bool]:
        """
        Check if operator replied with approval.
        
        Args:
            thread_id: Email thread ID to check for responses
            
        Returns:
            True if approved, False if rejected, None if no response
        """
        logger.info(f"Checking for approval response in thread: {thread_id}")
        
        if not self.service:
            logger.error("Gmail service not initialized")
            return None
        
        try:
            thread = self.service.users().threads().get(userId='me', id=thread_id).execute()
            messages = thread.get('messages', [])
            
            # Skip the first message (our approval request)
            if len(messages) <= 1:
                logger.info("No response yet")
                return None
            
            # Check the latest response
            latest_message = messages[-1]
            payload = latest_message.get('payload', {})
            
            # Get email body
            body = ""
            if 'parts' in payload:
                for part in payload['parts']:
                    if part['mimeType'] == 'text/plain':
                        data = part['body'].get('data', '')
                        if data:
                            body = base64.urlsafe_b64decode(data).decode('utf-8')
                            break
            else:
                data = payload.get('body', {}).get('data', '')
                if data:
                    body = base64.urlsafe_b64decode(data).decode('utf-8')
            
            body_lower = body.lower()
            
            if 'approved' in body_lower:
                logger.info("Approval confirmed")
                return True
            else:
                logger.info("Approval not found in response, treating as rejection")
                return False
                
        except Exception as e:
            logger.error(f"Failed to check approval response: {e}")
            return None
