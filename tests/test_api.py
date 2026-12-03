import pytest
pytest.importorskip('langgraph.graph')
pytest.importorskip('langgraph.checkpoint.sqlite')
pytest.importorskip('langgraph.checkpoint.postgres')
pytest.importorskip('neo4j')
from datetime import datetime, timezone, timedelta
from uuid import uuid4
from fastapi.testclient import TestClient
from graphops.api import app


def test_api_roles_idempotency_and_approval(tmp_path,monkeypatch):
    op='o'*32; view='v'*32
    for k,v in {'GRAPHOPS_MODE':'demo','GRAPHOPS_OPERATOR_KEY':op,'GRAPHOPS_VIEWER_KEY':view,'GRAPHOPS_STATE_PATH':str(tmp_path/'state.db'),'GRAPHOPS_POSTGRES_URL':'','OPENAI_API_KEY':'','GRAPHOPS_VECTOR_SEARCH':'false'}.items():
        monkeypatch.setenv(k,v)
    oh={'Authorization':'Bearer '+op}; vh={'Authorization':'Bearer '+view}
    now=datetime.now(timezone.utc);uid=str(uuid4())
    body={'incident_id':uid,'service':'payment-service','question':'why failing?','start':(now-timedelta(minutes=30)).isoformat(),'end':now.isoformat()}
    with TestClient(app) as client:
        url='/api/v1/investigations'; item=f'{url}/{uid}'
        assert client.post(url,json=body).status_code==401
        assert client.post(url,json=body,headers=vh).status_code==403
        r=client.post(url,json=body,headers=oh);assert r.status_code==200,r.text
        assert r.json()['status']=='awaiting_approval'
        assert client.post(url,json=body,headers=oh).json()==r.json()
        assert client.post(url,json={**body,'question':'changed'},headers=oh).status_code==409
        assert client.get(item,headers=vh).status_code==200
        decision={'approved':True,'reason':'review deployment'}
        assert client.post(item+'/approval',json=decision,headers=vh).status_code==403
        result=client.post(item+'/approval',json=decision,headers=oh)
        assert result.status_code==200,result.text
        assert result.json()['status']=='approved_for_review'
        assert client.post(item+'/approval',json=decision,headers=oh).json()==result.json()
        assert client.post(item+'/approval',json={'approved':False,'reason':'changed'},headers=oh).status_code==409
