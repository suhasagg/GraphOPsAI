"""Run against the local synthetic demo server after startup."""
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4
import httpx


def main():
    now=datetime.now(timezone.utc)
    uid=str(uuid4())
    body={'incident_id':uid,'service':'payment-service','question':'Why are payments failing?','start':(now-timedelta(minutes=30)).isoformat(),'end':now.isoformat()}
    with httpx.Client(base_url=os.getenv('GRAPHOPS_BASE_URL','http://localhost:8000'),headers={'Authorization':'Bearer '+os.environ['GRAPHOPS_OPERATOR_KEY']},timeout=60) as client:
        url='/api/v1/investigations'
        r=client.post(url,json=body);r.raise_for_status();s=r.json()
        assert s['mode']=='demo' and s['status']=='awaiting_approval' and s['hypothesis']['candidate']=='redis-cache',s
        print('Hypothesis:',s['hypothesis'])
        r=client.post(f'{url}/{uid}/approval',json={'approved':True,'reason':'Synthetic smoke test: manual review only'});r.raise_for_status();s=r.json()
        assert s['handoff']['executed'] is False
        print('Manual review record:',s['handoff'])

if __name__=='__main__':
    main()
