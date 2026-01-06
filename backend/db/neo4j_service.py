import os
from neo4j import GraphDatabase
from dotenv import load_dotenv

load_dotenv()

class Neo4jService:
    def __init__(self):
        uri = os.getenv("NEO4J_URI")
        user = os.getenv("NEO4J_USER")
        password = os.getenv("NEO4J_PASS")
        database = os.getenv("NEO4J_DATABASE", "neo4j")
        
        self.driver = GraphDatabase.driver(uri, auth=(user, password))
        self.database = database

    def close(self):
        self.driver.close()

    def query(self, cypher, parameters=None):
        with self.driver.session(database=self.database) as session:
            result = session.run(cypher, parameters)
            return [record.data() for record in result]

    def init_schema(self):
        # Create constraints and indexes
        queries = [
            "CREATE CONSTRAINT IF NOT EXISTS FOR (b:BusinessUnit) REQUIRE b.id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (d:Document) REQUIRE d.id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (c:Concept) REQUIRE c.id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (cm:Community) REQUIRE cm.id IS UNIQUE",
            "CREATE INDEX IF NOT EXISTS FOR (c:Concept) ON (c.bu_id)",
            "CREATE INDEX IF NOT EXISTS FOR (cm:Community) ON (cm.bu_id)"
        ]
        
        for q in queries:
            try:
                self.query(q)
            except Exception as e:
                print(f"Error initializing Neo4j schema: {e}")
        
        print("Neo4j schema initialized.")

# Singleton instance
neo4j_client = Neo4jService()
