"""Abandon a real lease, restart the worker and verify the saved result. No servers needed."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

from fastapi.testclient import TestClient
from leasequeue import Queue


def check():
    with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ):
        path = Path(folder) / 'test.sqlite3'
        os.environ.pop('FLOWPILOT_QUEUE_DSN', None)  # Also isolates the spawned worker.
        os.environ.update(FLOWPILOT_PROVIDER='mock', FLOWPILOT_TRACEDOCK='0',
                          FLOWPILOT_QUEUE=str(path), FLOWPILOT_DB=str(Path(folder) / 'runs.sqlite3'))
        from app import app
        graph = dict(name='Recovery', nodes=[dict(id=t, type=t, text='', x=i*200, y=0)
                                             for i, t in enumerate(['input', 'output'])],
                     edges=[dict(source='input', target='output')])
        with TestClient(app, base_url='http://127.0.0.1:8100') as client:
            def submit(priority):
                return client.post('/api/jobs', json=dict(graph=graph, input='persisted',
                                                           priority=priority)).raise_for_status().json()['id']
            low, high = submit(-10), submit(10)
        # Child takes a short lease and exits without acknowledgement or renewal.
        subprocess.run([sys.executable, '-c',
                        'from leasequeue import Queue; import sys; '
                        'job=Queue(sys.argv[1]).claim(lease=0.5); assert job.id==int(sys.argv[2])',
                        str(path), str(high)], check=True, timeout=20)
        queue = Queue(path)
        row = queue.get(high)
        if row['state'] == 'leased':
            time.sleep(max(0, row['expires_at'] - time.time()) + .02)
        subprocess.run([sys.executable, 'worker.py', '--once'], check=True, timeout=20)
        row = queue.get(high)
        assert row['state'] == 'done' and row['attempts'] == 2
        assert row['result']['output'] == 'persisted' and queue.get(low)['state'] == 'queued'
        print('Recovered priority job after child exit, attempt 2. Earlier low-priority job still queued.')


if __name__ == '__main__':
    check()
