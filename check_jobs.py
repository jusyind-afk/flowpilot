"""End-to-end assertions for a disposable mock API + worker, including Docker."""
import argparse
import json
import time
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request
from uuid import uuid4


def api(path='', *, body=None, method=None):
    request = Request('http://127.0.0.1:8100/api/' + path,
                      data=None if body is None else json.dumps(body).encode(),
                      headers={'Content-Type': 'application/json'}, method=method)
    with build_opener(ProxyHandler({})).open(request, timeout=5) as response:
        return json.load(response)


def submit(text, kinds=('input', 'llm', 'output'), **options):
    nodes = [dict(id=kind, type=kind, x=240*i, y=0, text='{{input}}' if i and i < len(kinds)-1 else '')
             for i, kind in enumerate(kinds)]
    edges = [dict(source=a, target=b) for a, b in zip(kinds, kinds[1:])]
    graph = dict(name='Queue check', nodes=nodes, edges=edges)
    return api('jobs', body=dict(graph=graph, input=text, **options))


def wait(job_id, seconds=20):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        job = api(f'jobs/{job_id}')
        if job['state'] in ('done', 'dead', 'cancelled'):
            return job
        time.sleep(.15)
    raise TimeoutError(f'Job {job_id} did not reach a terminal state')


def check(*, retrieval=False):
    assert api('info')['provider'] == 'mock'
    marker = uuid4().hex
    pending = submit(marker, delay=300, priority=70)
    assert pending['state'] == 'queued' and pending['priority'] == 70
    assert marker not in json.dumps(pending)
    assert api(f"jobs/{pending['id']}", method='DELETE')['state'] == 'cancelled'
    jobs = [submit(marker+str(i), priority=i) for i in range(4)]
    for i, job in enumerate(jobs):
        row = wait(job['id'])
        assert row['state'] == 'done' and row['attempts'] == 1
        assert row['result']['output'] == '[mock] ' + marker + str(i)
        assert marker not in json.dumps(row['result']['events'])
        assert not {'token', 'input', 'graph', 'payload'} & row.keys()
    assert wait(pending['id'])['attempts'] == 0
    try:
        api(f"jobs/{jobs[0]['id']}", method='DELETE')
    except HTTPError as exc:
        assert exc.code == 409
    else:
        raise AssertionError('Completed job was cancelled')
    if retrieval:
        task = submit('reset password link', ('input', 'retrieve', 'llm', 'output'))
        row = wait(task['id'])
        assert row['state'] == 'done'
        assert '[mock] [1] reset.md:1-3' in row['result']['output']
        assert '15 minutes' in row['result']['output']
        print('Verified worker → RAGForge → mock output with line references.')
    print('Verified cancellation, four independent jobs, result metadata and terminal conflicts.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--retrieval', action='store_true', help='Also require a seeded RAGForge service')
    check(**vars(parser.parse_args()))
