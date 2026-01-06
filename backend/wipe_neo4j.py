import os
from db.neo4j_service import neo4j_client
from dotenv import load_dotenv

# Load env vars
load_dotenv()

def wipe_db():
    print("Connecting to Neo4j...")
    try:
        # Delete all nodes and relationships
        print("Executing: MATCH (n) DETACH DELETE n")
        neo4j_client.query("MATCH (n) DETACH DELETE n")
        print("Neo4j database wiped successfully.")
        
        # Verify
        result = neo4j_client.query("MATCH (n) RETURN count(n) as count")
        count = result[0]['count']
        print(f"Remaining nodes: {count}")
        
    except Exception as e:
        print(f"Error wiping database: {e}")

if __name__ == "__main__":
    wipe_db()
