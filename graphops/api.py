"""Single-worker API with durable checkpointing and role-gated approvals."""
from contextlib import asynccontextmanager, ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock, BoundedSemaphore
from typing import Annotated
from uuid import UUID
import hmac
import logging
import time

from fastapi import FastAPI, Depends, HTTPException, Header, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, model_validator
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST
from langgraph.types import Command
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.checkpoint.postgres import PostgresSaver
from openai import OpenAI
from .config import Settings
from .demo import DemoSources
from .retrieval import LiveSources
from .workflow import build_graph
from .domain import SERVICE_RE

log = logging.getLogger(__name__)
RUNS = Counter('graphops_runs_total','Investigation API operations',['operation','outcome'])
LATENCY = Histogram('graphops_operation_seconds','Investigation operation duration',['operation'])

@asynccontextmanager
async def lifespan(app):
    cfg = Settings()
    cfg.validate()
    with ExitStack() as stack:
        ai = stack.enter_context(OpenAI(api_key=cfg.openai_key, timeout=cfg.timeout, max_retries=0)) if cfg.openai_key else None
        if cfg.postgres_url:
            # A pooled saver is safe for concurrent checkpoint calls within the worker.
            from psycopg_pool import ConnectionPool
            from psycopg.rows import dict_row
            pool = stack.enter_context(ConnectionPool(conninfo=cfg.postgres_url, min_size=1, max_size=8,
                kwargs={'autocommit':True,'prepare_threshold':0,'row_factory':dict_row}))
            saver = PostgresSaver(pool)
            saver.setup()
        else:
            Path(cfg.state_path).parent.mkdir(parents=True, exist_ok=True)
            saver = stack.enter_context(SqliteSaver.from_conn_string(cfg.state_path))
            saver.setup()
        sources = DemoSources() if cfg.mode == 'demo' else LiveSources(cfg, ai)
        stack.callback(sources.close)
        app.state.cfg = cfg
        app.state.graph = build_graph(sources, saver, cfg, ai)
        app.state.locks = [Lock() for _ in range(64)]
        app.state.capacity = BoundedSemaphore(4)
        yield

app = FastAPI(title='GraphOps AI', version='0.1.0', lifespan=lifespan)

@app.middleware('http')
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
    return response


def role(request: Request, authorization: Annotated[str | None, Header()] = None):
    token = (authorization or '').removeprefix('Bearer ') if (authorization or '').startswith('Bearer ') else ''
    cfg = request.app.state.cfg
    if hmac.compare_digest(token.encode(), cfg.operator_key.encode()):
        return 'operator'
    if hmac.compare_digest(token.encode(), cfg.viewer_key.encode()):
        return 'viewer'
    raise HTTPException(401, 'Invalid credentials', headers={'WWW-Authenticate':'Bearer'})


def operator(r: Annotated[str, Depends(role)]):
    if r != 'operator':
        raise HTTPException(403, 'Operator required')
    return r


class Investigation(BaseModel):
    incident_id: UUID = Field(description='Client-generated UUID; reuse for idempotent retry')
    service: str = Field(min_length=1,max_length=64)
    question: str = Field(min_length=1,max_length=1000)
    start: datetime
    end: datetime

    @model_validator(mode='after')
    def check_window(self):
        if not SERVICE_RE.fullmatch(self.service):
            raise ValueError('Invalid service ID')
        if self.start.utcoffset() is None or self.end.utcoffset() is None:
            raise ValueError('Timezone-aware timestamps required')
        if self.start >= self.end or self.end-self.start > timedelta(hours=24):
            raise ValueError('Window must be positive and at most 24h')
        if self.end > datetime.now(timezone.utc)+timedelta(minutes=1):
            raise ValueError('End cannot be in the future')
        return self

class Approval(BaseModel):
    approved: bool
    reason: str = Field(min_length=1,max_length=500)


def config(incident_id):
    return {'configurable':{'thread_id':str(incident_id)},'recursion_limit':40}


def public(snapshot):
    values = dict(snapshot.values)
    pending = [i.value for task in snapshot.tasks for i in task.interrupts]
    if pending:
        values['status'] = 'awaiting_approval'
    elif snapshot.next:
        values['status'] = 'interrupted_execution'
    values['pending_approval'] = pending
    return values


def snapshot_for(request, incident_id):
    return request.app.state.graph.get_state(config(incident_id))


def guard(request, incident_id, operation, fn):
    # Fixed stripes avoid unbounded lock memory. Do not run multiple API processes.
    lock = request.app.state.locks[incident_id.int % 64]
    cap = request.app.state.capacity
    if not cap.acquire(blocking=False):
        raise HTTPException(429, 'Investigation capacity reached', headers={'Retry-After':'5'})
    start = time.monotonic()
    try:
        if not lock.acquire(blocking=False):
            raise HTTPException(409,'Incident or lock stripe busy; retry shortly')
        try:
            result = fn()
            RUNS.labels(operation,'ok').inc()
            return result
        finally:
            lock.release()
    except HTTPException:
        RUNS.labels(operation,'rejected').inc()
        raise
    except Exception:
        RUNS.labels(operation,'error').inc()
        log.exception('Workflow operation failed: %s', operation)
        raise HTTPException(503,'Workflow unavailable; retry same incident ID') from None
    finally:
        cap.release()
        LATENCY.labels(operation).observe(time.monotonic()-start)

@app.post('/api/v1/investigations')
def investigate(body: Investigation, request: Request, _: Annotated[str, Depends(operator)]):
    def run():
        g = request.app.state.graph
        c = config(body.incident_id)
        initial = {'incident_id':str(body.incident_id),'service':body.service,'question':body.question,
                   'start':body.start.astimezone(timezone.utc).isoformat(),'end':body.end.astimezone(timezone.utc).isoformat(), 'mode':request.app.state.cfg.mode}
        old = g.get_state(c)
        if old.values:
            if any(old.values.get(k) != v for k,v in initial.items()):
                raise HTTPException(409,'Incident UUID already associated with different input')
            if old.next and not public(old)['pending_approval']:
                g.invoke(None,c)  # recover a failed/incomplete checkpoint, not an approval interrupt
            return public(g.get_state(c))
        g.invoke(initial,c)
        return public(g.get_state(c))
    return guard(request,body.incident_id,'investigate',run)

@app.get('/api/v1/investigations/{incident_id}')
def get_incident(incident_id:UUID, request:Request, _:Annotated[str,Depends(role)]):
    snap = snapshot_for(request,incident_id)
    if not snap.values:
        raise HTTPException(404,'Incident not found')
    return public(snap)

@app.post('/api/v1/investigations/{incident_id}/approval')
def approve(incident_id:UUID, body:Approval, request:Request, actor:Annotated[str,Depends(operator)]):
    if not body.reason.strip():
        raise HTTPException(422,'Approval reason cannot be blank')
    def run():
        g = request.app.state.graph
        c = config(incident_id)
        snap = g.get_state(c)
        if not snap.values:
            raise HTTPException(404,'Incident not found')
        current = public(snap)
        if not current['pending_approval']:
            d = current.get('decision',{})
            if d.get('approved') == body.approved and d.get('reason') == body.reason and d.get('actor') == actor:
                return current
            raise HTTPException(409,'No pending approval')
        g.invoke(Command(resume={'approved':body.approved,'reason':body.reason,'actor':actor}),c)
        return public(g.get_state(c))
    return guard(request,incident_id,'approval',run)

@app.get('/healthz')
def health():
    return {'status':'alive'}

@app.get('/readyz')
def ready(request: Request):
    # Check checkpoint store connectivity without exposing user data.
    try:
        request.app.state.graph.get_state(config(UUID(int=0)))
    except Exception:
        raise HTTPException(503,'Checkpoint store unavailable') from None
    return {'status':'ready','mode':request.app.state.cfg.mode}

@app.get('/metrics')
def metrics(_:Annotated[str,Depends(role)]):
    return Response(generate_latest(),media_type=CONTENT_TYPE_LATEST)

STATIC = Path(__file__).parent/'static'
@app.get('/', include_in_schema=False)
def dashboard():
    return FileResponse(STATIC/'index.html')

@app.get('/app.js', include_in_schema=False)
def app_js():
    return FileResponse(STATIC/'app.js',media_type='application/javascript')

@app.get('/style.css', include_in_schema=False)
def style():
    return FileResponse(STATIC/'style.css',media_type='text/css')
