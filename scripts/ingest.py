"""Load a reviewed JSON topology snapshot. Run with separate write credentials.
Relationships are upserted, not removed. Runbooks are bounded before ingestion.
"""
import argparse
import json
import os
from datetime import datetime
from neo4j import GraphDatabase
from graphops.domain import SERVICE_RE

SCHEMA = [
    'CREATE CONSTRAINT service_id IF NOT EXISTS FOR (n:Service) REQUIRE n.id IS UNIQUE',
    'CREATE CONSTRAINT deployment_id IF NOT EXISTS FOR (n:Deployment) REQUIRE n.id IS UNIQUE',
    'CREATE CONSTRAINT incident_id IF NOT EXISTS FOR (n:Incident) REQUIRE n.id IS UNIQUE',
    'CREATE CONSTRAINT team_name IF NOT EXISTS FOR (n:Team) REQUIRE n.name IS UNIQUE',
    'CREATE CONSTRAINT runbook_id IF NOT EXISTS FOR (n:Runbook) REQUIRE n.id IS UNIQUE',
]
WRITES = {
    'services': 'UNWIND $rows AS r MERGE (s:Service {id:r.id}) SET s.name=r.name',
    'dependencies': 'UNWIND $rows AS r MATCH (s:Service {id:r.source}), (d:Service {id:r.target}) MERGE (s)-[:DEPENDS_ON]->(d)',
    'teams': 'UNWIND $rows AS r MATCH (s:Service {id:r.service}) MERGE (t:Team {name:r.name}) MERGE (t)-[:OWNS]->(s)',
    'deployments': 'UNWIND $rows AS r MATCH (s:Service {id:r.service}) MERGE (d:Deployment {id:r.id}) SET d.version=r.version,d.timestamp=datetime(r.timestamp) MERGE (d)-[:MODIFIES]->(s)',
    'incidents': 'UNWIND $rows AS r MATCH (s:Service {id:r.service}) MERGE (i:Incident {id:r.id}) SET i.summary=r.summary,i.timestamp=datetime(r.timestamp) MERGE (i)-[:AFFECTS]->(s)',
    'runbooks': 'UNWIND $rows AS r MATCH (s:Service {id:r.service}) MERGE (b:Runbook {id:r.id}) SET b.text=r.text,b.embedding=r.embedding MERGE (b)-[:DOCUMENTS]->(s)',
}


def validate(data):
    services = {s['id'] for s in data['services']}
    if not all(SERVICE_RE.fullmatch(s) for s in services):
        raise ValueError('Invalid service ID')
    for kind in WRITES:
        rows = data.get(kind, [])
        if not isinstance(rows, list) or len(rows)>100000:
            raise ValueError(f'Invalid collection: {kind}')
        for row in rows:
            targets = [row['source'],row['target']] if kind=='dependencies' else ([row['service']] if kind!='services' else [row['id']])
            if not set(targets).issubset(services):
                raise ValueError(f'Unresolved service reference in {kind}')
            if kind in {'deployments','incidents'} and datetime.fromisoformat(row['timestamp']).utcoffset() is None:
                raise ValueError('Timezone-aware event timestamp required')
            if kind=='runbooks' and len(row['text'])>12000:
                raise ValueError('Runbook text too long')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input')
    parser.add_argument('--embed',action='store_true')
    args = parser.parse_args()
    with open(args.input,encoding='utf-8') as f:
        data=json.load(f)
    validate(data)
    if args.embed:
        from openai import OpenAI
        with OpenAI(timeout=15,max_retries=1) as ai:
            for row in data.get('runbooks',[]):
                row['embedding']=ai.embeddings.create(model=os.getenv('OPENAI_EMBEDDING_MODEL','text-embedding-3-small'),input=row['text'],dimensions=1536).data[0].embedding
    else:
        for row in data.get('runbooks',[]):
            row['embedding']=None
    with GraphDatabase.driver(os.environ['NEO4J_URI'],auth=(os.environ['NEO4J_INGEST_USER'],os.environ['NEO4J_INGEST_PASSWORD'])) as driver:
        db=os.getenv('NEO4J_DATABASE','neo4j')
        for query in SCHEMA:
            driver.execute_query(query,database_=db)
        if args.embed:
            driver.execute_query("CREATE VECTOR INDEX runbook_embedding IF NOT EXISTS FOR (n:Runbook) ON (n.embedding) OPTIONS {indexConfig: {`vector.dimensions`:1536, `vector.similarity_function`:'cosine'}}",database_=db)
        for name,query in WRITES.items():
            rows=data.get(name,[])
            for i in range(0,len(rows),500):
                driver.execute_query(query,rows=rows[i:i+500],database_=db)
    print('Snapshot upsert complete. Stale relationships are not deleted.')

if __name__=='__main__':
    main()
