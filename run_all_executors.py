"""Run executor workflow for multiple orders."""
import os
import sys
import json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ["GOOGLE_CLOUD_PROJECT"] = "beckett-app"

import vertexai
from vertexai.preview import reasoning_engines

PROJECT_ID = "beckett-app"
LOCATION = "us-central1"
AGENT_RESOURCE_ID = "projects/686190245183/locations/us-central1/reasoningEngines/2462494828869451776"

# Orders to process
ORDERS = ["166052", "209961"]

def main():
    print("=" * 70)
    print("RUNNING EXECUTOR WORKFLOWS FOR ALL ORDERS")
    print("=" * 70)
    print()
    
    vertexai.init(project=PROJECT_ID, location=LOCATION)
    agent = reasoning_engines.ReasoningEngine(AGENT_RESOURCE_ID)
    print("Connected to Vertex AI Agent")
    print()
    
    results = {}
    
    for operative_id in ORDERS:
        print("=" * 70)
        print(f"EXECUTOR: Order {operative_id}")
        print("=" * 70)
        
        try:
            response = agent.query(
                mode="executor",
                operative_id=operative_id
            )
            
            results[operative_id] = response
            
            print(f"Status: {response.get('status')}")
            
            tool_d = response.get('tool_d', {})
            if tool_d:
                print(f"  Line Items Created: {tool_d.get('line_items_updated', 0)}")
                print(f"  Line Items Skipped: {tool_d.get('line_items_skipped', 0)}")
                print(f"  Creatives Created: {tool_d.get('creatives_created', 0)}")
                print(f"  GAM Order ID: {tool_d.get('gam_order_id')}")
                if tool_d.get('errors'):
                    print(f"  Errors: {tool_d.get('errors')}")
            
        except Exception as e:
            print(f"ERROR: {e}")
            results[operative_id] = {"status": "error", "error": str(e)}
        
        print()
    
    print("=" * 70)
    print("FINAL SUMMARY")
    print("=" * 70)
    
    for operative_id, result in results.items():
        status = result.get('status', 'unknown')
        tool_d = result.get('tool_d', {})
        created = tool_d.get('line_items_updated', 0)
        skipped = tool_d.get('line_items_skipped', 0)
        print(f"  Order {operative_id}: {status} (Created: {created}, Skipped: {skipped})")
    
    print("=" * 70)

if __name__ == "__main__":
    main()

