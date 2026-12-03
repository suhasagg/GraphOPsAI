import pytest
pytest.importorskip('langgraph.graph')
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from graphops.workflow import build_graph
from graphops.demo import DemoSources
from graphops.config import Settings


def initial(service='payment-service'):
    return {'incident_id':'id','service':service,'question':'why failing','start':'2026-12-03T02:00:00+00:00','end':'2026-12-03T03:00:00+00:00','mode':'demo'}


def test_parallel_join_retry_and_approval():
    g=build_graph(DemoSources(),InMemorySaver(),Settings())
    c={'configurable':{'thread_id':'one'},'recursion_limit':40}
    g.invoke(initial(),c)
    snap=g.get_state(c)
    assert snap.values['round']==2
    assert snap.values['hypothesis']['candidate']=='redis-cache'
    assert snap.values['evaluation']['passed']
    assert any(t.interrupts for t in snap.tasks)
    out=g.invoke(Command(resume={'approved':True,'actor':'operator','reason':'review diff'}),c)
    assert out['status']=='approved_for_review' and out['handoff']['executed'] is False


def test_rejection():
    g=build_graph(DemoSources(),InMemorySaver(),Settings());c={'configurable':{'thread_id':'two'}}
    g.invoke(initial(),c)
    out=g.invoke(Command(resume={'approved':False,'actor':'operator','reason':'not enough confidence'}),c)
    assert out['status']=='rejected' and 'handoff' not in out


def test_bounded_retry():
    g=build_graph(DemoSources(),InMemorySaver(),Settings());c={'configurable':{'thread_id':'three'},'recursion_limit':40}
    out=g.invoke(initial('unknown'),c)
    assert out['status']=='inconclusive' and out['round']==3
