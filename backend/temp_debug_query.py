from db.neo4j_service import neo4j_client

query = """
MATCH (c:Chunk)-[:MENTIONS]->(e:Entity)
WHERE e.name_lc CONTAINS toLower('7m')
  AND e.type_lc CONTAINS toLower('product')
  AND toLower(c.text) CONTAINS toLower('load capacitance')
RETURN e.name AS entity, e.type AS type, c.text AS snippet
LIMIT 50
"""

print(f"Executing Query:\n{query}")
try:
    result = neo4j_client.query(query)
    print(f"Result: {result}")
except Exception as e:
    print(f"Error: {e}")
