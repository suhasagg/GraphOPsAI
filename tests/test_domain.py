from copy import deepcopy
import pytest
from graphops.domain import rule_hypothesis, evaluate, handoff_record, candidates, evidence
from graphops.demo import DemoSources


def state_for(service='payment-service'):
    s={'incident_id':'demo-id','service':service,'question':'why failing?','start':'2026-12-03T02:00:00+00:00','end':'2026-12-03T03:00:00+00:00','mode':'demo'}
    sources=DemoSources()
    s['graph_evidence'],s['graph_errors']=sources.graph(s)
    s['targets']=candidates(s)
    s['metric_evidence'],s['metric_errors']=sources.metrics(s)
    s['log_evidence'],s['log_errors']=sources.logs(s)
    s['hypothesis']=rule_hypothesis(s)
    s['evaluation']=evaluate(s,s['hypothesis'])
    return s


def test_multihop():
    s=state_for('api-gateway')
    assert 'redis-cache' in s['targets']
    assert s['hypothesis']['candidate']=='redis-cache'
    assert s['evaluation']['passed']


def test_correlated_local_failure_beats_propagated():
    s=state_for()
    assert s['hypothesis']['candidate']=='redis-cache'
    assert s['hypothesis']['action']=='review_rollback'
    assert s['evaluation']['passed']


def test_unknown_citation_rejected():
    s=state_for(); s['hypothesis']['evidence_ids'].append('invented')
    assert not evaluate(s,s['hypothesis'])['passed']


def test_wrong_service_rejected():
    s=state_for(); s['hypothesis']['candidate']='unrelated'
    assert not evaluate(s,s['hypothesis'])['passed']


def test_unsafe_action_rejected():
    s=state_for(); s['hypothesis']['action']='delete_database'
    assert not evaluate(s,s['hypothesis'])['passed']


def test_incomplete_retrieval_fails_closed():
    s=state_for(); s['metric_errors']=['timeout']
    assert not evaluate(s,s['hypothesis'])['passed']


def test_missing_deployment_rejects_rollback():
    s=state_for(); s['hypothesis']['evidence_ids']=[x for x in s['hypothesis']['evidence_ids'] if x not in {e['id'] for e in s['graph_evidence'] if e['kind']=='deployment'}]
    assert not evaluate(s,s['hypothesis'])['passed']


def test_approval_required():
    s=state_for()
    with pytest.raises(ValueError): handoff_record(s,False,'operator','no')
    s['evaluation']['passed']=False
    with pytest.raises(ValueError): handoff_record(s,True,'operator','yes')


def test_handoff_stable_and_nonexecuting():
    s=state_for(); a=handoff_record(s,True,'operator','review'); b=handoff_record(s,True,'operator','review')
    assert a==b and not a['executed']


def test_unknown_service_inconclusive():
    s=state_for('unknown'); assert s['hypothesis']['candidate'] is None and not s['evaluation']['passed']


def test_stable_evidence_ids():
    e=evidence('log','s','error',{'a':1,'b':2},'test'); f=evidence('log','s','error',{'b':2,'a':1},'test')
    assert e['id']==f['id']


def test_invalid_refs_type():
    s=state_for(); s['hypothesis']['evidence_ids']=[{'bad':'input'}]
    assert not evaluate(s,s['hypothesis'])['passed']
