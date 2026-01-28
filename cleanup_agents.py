"""List and cleanup old Vertex AI agents (Reasoning Engines)."""
import vertexai
from vertexai.preview import reasoning_engines

PROJECT_ID = "beckett-app"
LOCATION = "us-central1"

vertexai.init(project=PROJECT_ID, location=LOCATION)

print("=" * 70)
print("LISTING ALL DEPLOYED REASONING ENGINES")
print("=" * 70)

# List all reasoning engines
engines = reasoning_engines.ReasoningEngine.list()

print(f"\nFound {len(engines)} reasoning engines:\n")

# Sort by create time (newest first)
engines_sorted = sorted(engines, key=lambda x: x.create_time, reverse=True)

for i, engine in enumerate(engines_sorted):
    # Extract ID from resource name
    engine_id = engine.resource_name.split("/")[-1]
    create_time = engine.create_time.strftime("%Y-%m-%d %H:%M:%S") if engine.create_time else "Unknown"
    
    status = "[LATEST]" if i == 0 else "[OLD]   "
    print(f"{status} ID: {engine_id}")
    print(f"         Created: {create_time}")
    print(f"         Resource: {engine.resource_name}")
    print()

# Keep track of latest
if engines_sorted:
    latest = engines_sorted[0]
    latest_id = latest.resource_name.split("/")[-1]
    print("=" * 70)
    print(f"LATEST AGENT TO KEEP: {latest_id}")
    print("=" * 70)
    
    # Ask about deletion
    old_engines = engines_sorted[1:]
    if old_engines:
        print(f"\n{len(old_engines)} old agent(s) to delete:")
        for engine in old_engines:
            engine_id = engine.resource_name.split("/")[-1]
            print(f"  - {engine_id}")
        
        print("\nTo delete old agents, run: python cleanup_agents.py --delete")
    else:
        print("\nNo old agents to clean up!")

# Check if --delete flag passed
import sys
if "--delete" in sys.argv:
    print("\n" + "=" * 70)
    print("DELETING OLD AGENTS")
    print("=" * 70)
    
    for engine in old_engines:
        engine_id = engine.resource_name.split("/")[-1]
        print(f"\nDeleting {engine_id}...")
        try:
            engine.delete()
            print(f"  Deleted successfully!")
        except Exception as e:
            print(f"  Error: {e}")
    
    print("\nCleanup complete!")

