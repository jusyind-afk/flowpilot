"""Compare retries with and without a key across two real API processes and a restart."""

import multiprocessing
import os
import socket
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Barrier

import httpx
import uvicorn


def serve(listener, folder):
    os.environ.pop('FLOWPILOT_QUEUE_DSN', None)  # Never target a configured PostgreSQL queue.
    os.environ.update(FLOWPILOT_PROVIDER='mock', FLOWPILOT_TRACEDOCK='0',
                      FLOWPILOT_QUEUE=str(folder / 'jobs.db'), FLOWPILOT_DB=str(folder / 'runs.db'))
    config = uvicorn.Config('app:app', proxy_headers=False, log_level='warning', access_log=False)
    uvicorn.Server(config).run(sockets=[listener])


@contextmanager
def server(folder):
    # Reserve a loopback port before spawning. Never connect to an existing user service.
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
        process = multiprocessing.get_context('spawn').Process(target=serve, args=(listener, folder))
        process.start()
        try:
            with httpx.Client(base_url=f'http://127.0.0.1:{port}', trust_env=False, timeout=10) as client:
                deadline = time.monotonic() + 20
                while process.is_alive() and time.monotonic() < deadline:
                    try:
                        client.get('/api/info').raise_for_status()
                    except httpx.ConnectError:
                        time.sleep(.05)
                        continue
                    yield client
                    return
                raise RuntimeError('Temporary API did not start')
        finally:
            process.terminate()
            process.join(5)
            if process.is_alive():
                process.kill()
                process.join()


def check(folder):
    graph = dict(name='Retry lab', nodes=[dict(id=t, type=t, x=200*i, y=0, text='')
                                         for i, t in enumerate(('input', 'output'))],
                 edges=[dict(source='input', target='output')])
    body = dict(graph=graph, input='same input', delay=300)
    headers = {'Idempotency-Key': 'retry-lab:1'}
    with server(folder) as a, server(folder) as b:
        for keyed in (False, True):
            start = Barrier(8, timeout=10)

            def send(i):
                start.wait()
                return (a, b)[i % 2].post('/api/jobs', json=body, headers=headers if keyed else {}).raise_for_status()

            with ThreadPoolExecutor(8) as pool:
                replies = list(pool.map(send, range(8)))
            ids = {r.json()['id'] for r in replies}
            label = 'Shared key' if keyed else 'No key'
            print(f'{label}: 8 requests -> {len(ids)} distinct job ID(s)')
            assert len(ids) == (1 if keyed else 8)
            if keyed:
                flags = [r.headers['Idempotency-Replayed'] for r in replies]
                assert sorted(flags) == ['false'] + ['true'] * 7
        assert len(a.get('/api/jobs').raise_for_status().json()) == 9
        # Record the original response only as an oracle. The retry sends no ID.
        original = replies[0].json()
    with server(folder) as restarted:
        retry = restarted.post('/api/jobs', headers=headers, json=body).raise_for_status()
        assert retry.headers['Idempotency-Replayed'] == 'true' and retry.json() == original
        conflict = restarted.post('/api/jobs', headers=headers, json={**body, 'delay': 0})
        assert conflict.status_code == 409
        assert len(restarted.get('/api/jobs').raise_for_status().json()) == 9
        print('After restart: same ID and schedule; changed delay -> 409. No worker started.')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as root:
        check(Path(root))
