"""Maintainers only: refresh the checked-in public RAGForge fixture, never its local KB."""
from pathlib import Path
import json

here = Path(__file__).resolve().parent
source = here.parents[1] / 'ragforge' / 'docs'
sample = (source / 'corpus.js').read_text(encoding='utf8')
docs = json.loads(sample.removeprefix('const collection = ').strip().removesuffix(';'))['docs']
assert {d['source'] for d in docs} == {'invoice.md', 'returns.md', 'shipping.txt', 'reset.md'}
engine = (source / 'search.js').read_text(encoding='utf8').split('if(typeof module')[0]
code = '// Generated from github.com/jusyind-afk/ragforge (MIT), via sync-sample.py.\n'
code += engine + '\nconst corpus = ' + json.dumps(docs, ensure_ascii=False, indent=2) + ';\n'
code += 'export const rank = query => search(corpus, query, 0.5).slice(0,3);\n'
(here / 'sample.mjs').write_text(code, encoding='utf8', newline='\n')
