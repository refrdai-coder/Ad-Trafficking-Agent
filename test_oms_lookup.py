"""Test OMS lookup for valid and invalid IDs."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ["GOOGLE_CLOUD_PROJECT"] = "beckett-app"

from src.services.boostr_service import BoostrService

# Initialize Boostr service
config = {'boostr': {'api_url': None, 'api_key': None}}
boostr = BoostrService(config)

print("=" * 60)
print("OMS (BOOSTR) LOOKUP TEST")
print("=" * 60)

# Test IDs
test_ids = [
    ("911151", "GAM Test Push 12082025", True),   # Valid - exists in Boostr
    ("911152", "Golden Corral 2025 Upfront", True),  # Valid - exists in Boostr
    ("911153", "Delta 2025 NWSL", True),           # Valid - exists in Boostr
    ("166052", "Not in Boostr", False),            # Invalid - doesn't exist
    ("215891", "Not in Boostr", False),            # Invalid - doesn't exist
    ("209961", "Not in Boostr", False),            # Invalid - doesn't exist
]

print()
for order_id, expected_name, should_exist in test_ids:
    print(f"Testing ID: {order_id}")
    result = boostr.validate_order(order_id)
    
    exists = result.get("exists", False)
    status = "[FOUND]" if exists else "[NOT FOUND]"
    
    if exists == should_exist:
        verdict = "PASS"
    else:
        verdict = "FAIL"
    
    print(f"  Result: {status}")
    print(f"  Expected: {'EXISTS' if should_exist else 'NOT EXISTS'}")
    print(f"  Test: {verdict}")
    
    if exists and result.get("order_data"):
        data = result["order_data"]
        print(f"  Name: {data.get('name')}")
        print(f"  Budget: {data.get('budget')}")
    
    print()

print("=" * 60)

