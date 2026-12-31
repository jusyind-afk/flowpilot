"""Run against disposable FlowPilot and RAGForge servers only; creates run history."""
import httpx
from uuid import uuid4


def check():
    marker = 'canary' + uuid4().hex
    graph = dict(name='Retrieval integration', nodes=[
        dict(id=kind, type=kind, x=i*220, y=0, text='')
        for i, kind in enumerate(['input', 'retrieve', 'output'])], edges=[
            dict(source='input', target='retrieve'), dict(source='retrieve', target='output')])
    with (httpx.Client(base_url='http://127.0.0.1:8200/api/', trust_env=False) as kb,
          httpx.Client(base_url='http://127.0.0.1:8100/api/', trust_env=False, timeout=15) as flow):
        assert kb.get('info').json()['service'] == 'ragforge'
        assert flow.get('info').json()['provider'] == 'mock'
        def run():
            stream = flow.post('run', json={'graph': graph, 'input': marker}).raise_for_status()
            assert 'complete' in stream.text
            return stream.text
        filename = marker + '.md'
        doc = kb.post('documents', files={'file': (filename, marker+' arrives on Tuesday.')}).raise_for_status().json()
        try:
            answer = kb.post('ask', json={'query': marker}).raise_for_status().json()
            assert '[1]' in answer['answer'] and 'Tuesday' in answer['answer']
            result = run()
            assert filename + ':1-1' in result and 'Tuesday' in result
            row = flow.get('runs').json()[0]
            assert 'Tuesday' in row['output'] and marker not in str(row['events'])
            assert any(e['node']=='retrieve' and e.get('elapsed_ms', -1)>=0 for e in row['events'])
        finally:
            kb.delete('documents/'+doc['id']).raise_for_status()
        assert 'No matching passages.' in run()
        print('Verified upload, citation, SSE, history metadata and post-delete miss.')


if __name__ == '__main__':
    check()
