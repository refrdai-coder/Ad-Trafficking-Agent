"""Mark all unread IO_TAGS emails as read to clear the queue."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ["GOOGLE_CLOUD_PROJECT"] = "beckett-app"

from src.services.email_service import EmailService

def main():
    email_service = EmailService(config={})
    gmail = email_service.service
    
    # Find all unread IO emails
    results = gmail.users().messages().list(
        userId="me",
        q="is:unread (subject:IO_TAGS OR subject:IO_TAGS_FILE)",
        maxResults=50
    ).execute()
    
    messages = results.get("messages", [])
    print(f"Found {len(messages)} unread IO emails")
    
    if not messages:
        print("No emails to mark as read")
        return
    
    # Mark all as read
    for msg in messages:
        msg_id = msg["id"]
        gmail.users().messages().modify(
            userId="me",
            id=msg_id,
            body={"removeLabelIds": ["UNREAD"]}
        ).execute()
        print(f"Marked {msg_id} as read")
    
    print(f"Done! Marked {len(messages)} emails as read")

if __name__ == "__main__":
    main()

