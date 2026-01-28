"""
Update Boostr IO records to set external_io_number.

This will link Boostr's internal IDs to the client's Operative IDs:
- 911153 (Delta 2025 NWSL) → external_io_number: 215891
- 911152 (Golden Corral 2025 Upfront) → external_io_number: 166052
- 911151 (GAM Test Push 12082025) → external_io_number: 209961
"""
import json
import requests
from google.cloud import secretmanager

# Get Boostr API key
client = secretmanager.SecretManagerServiceClient()
response = client.access_secret_version(
    request={"name": "projects/beckett-app/secrets/boostr-api-key/versions/latest"}
)
secret = json.loads(response.payload.data.decode("UTF-8"))
jwt = secret.get("jwt")

headers = {
    "Accept": "application/json",
    "Content-Type": "application/json",
    "Authorization": f"Bearer {jwt}"
}

# Mapping: Boostr ID → Client Operative ID
mapping = {
    911153: "215891",   # Delta 2025 NWSL
    911152: "166052",   # Golden Corral 2025 Upfront
    911151: "209961",   # GAM Test Push 12082025
}

print("=" * 70)
print("UPDATING BOOSTR IOs - Setting external_io_number")
print("=" * 70)

for boostr_id, operative_id in mapping.items():
    print(f"\nUpdating IO {boostr_id} -> external_io_number: {operative_id}")
    
    # Try PUT request to update the IO
    url = f"https://customers-dev.boostr.com/api/ios/{boostr_id}"
    
    payload = {
        "io": {
            "external_io_number": operative_id
        }
    }
    
    # Try PUT
    resp = requests.put(url, headers=headers, json=payload, timeout=30)
    print(f"  PUT Status: {resp.status_code}")
    
    if resp.status_code == 200:
        print(f"  SUCCESS! Updated external_io_number to {operative_id}")
    else:
        print(f"  Response: {resp.text[:200]}")
        
        # Try PATCH if PUT fails
        resp2 = requests.patch(url, headers=headers, json=payload, timeout=30)
        print(f"  PATCH Status: {resp2.status_code}")
        if resp2.status_code == 200:
            print(f"  SUCCESS via PATCH!")
        else:
            print(f"  PATCH Response: {resp2.text[:200]}")

# Verify the updates
print("\n" + "=" * 70)
print("VERIFYING UPDATES")
print("=" * 70)

resp = requests.get("https://customers-dev.boostr.com/api/ios", headers=headers, timeout=30)
ios = resp.json()

for io in ios:
    print(f"\n{io.get('name')}:")
    print(f"  id: {io.get('id')}")
    print(f"  external_io_number: {io.get('external_io_number')}")

