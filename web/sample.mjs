// Generated from github.com/jusyind-afk/ragforge (MIT), via sync-sample.py.
// Browser companion for the default lexical Python configuration on the example corpus.
function counts(text) {
  const terms = new Map();
  const add = t => terms.set(t, (terms.get(t) || 0) + 1);
  for (const [word, han] of text.normalize('NFKC').toLowerCase().matchAll(/([\u3400-\u4dbf\u4e00-\u9fff]+)|[a-z0-9]+/g)) {
    if (!han) add(word);
    else for (let i=0; i<word.length; i++) {
      add(word[i]);
      if (i) add(word.slice(i-1,i+1));
    }
  }
  return terms;
}

function search(corpus, query, weight) {
  const sum = a => a.reduce((x,y)=>x+y,0);
  const norm = m => Math.sqrt(sum([...m.values()].map(x=>x*x)));
  const q = counts(query);
  const docs = corpus.map(doc=>({...doc,terms:counts(doc.text),bm25:0,cosine:0,rank:{},parts:{}}));
  const average = sum(docs.map(d=>sum([...d.terms.values()])))/docs.length;
  for (const token of [...q.keys()].sort()) {
    const hits = docs.filter(d=>d.terms.has(token));
    const idf = Math.log1p((docs.length-hits.length+0.5)/(hits.length+0.5));
    for (const d of hits) {
      const tf=d.terms.get(token), len=sum([...d.terms.values()]);
      d.bm25 += idf*tf*2.2/(tf+1.2*(0.25+0.75*len/average));
      d.cosine += tf*q.get(token);
    }
  }
  for(const d of docs) if(d.cosine) d.cosine /= norm(q)*norm(d.terms);
  const by = key => (a,b) => b[key]-a[key] || (a.id<b.id?-1:a.id>b.id?1:0);
  for (const key of ['bm25','cosine']) {
    docs.sort(by(key)).forEach((d,i)=>{
      d.rank[key] = d[key]>0 ? i+1 : null;
      d.parts[key] = d[key]>0 ? (key==='bm25'?weight:1-weight)/(61+i) : 0;
    });
  }
  for (const d of docs) d.score = d.parts.bm25+d.parts.cosine;
  return docs.filter(d=>d.score>0).sort(by('score'));
}

const corpus = [
  {
    "id": "invoice.md#1",
    "source": "invoice.md",
    "start_line": 1,
    "end_line": 3,
    "text": "# Download an invoice / 下载发票\nOpen Orders, select a paid order and choose Download PDF. We also send the invoice by email.\n在订单中选择已付款的订单，点击“下载 PDF”。发票也会发送到邮箱。"
  },
  {
    "id": "reset.md#1",
    "source": "reset.md",
    "start_line": 1,
    "end_line": 3,
    "text": "# Reset a password / 重置密码\nOn the sign-in page choose Forgot password. The reset link in your email expires in 15 minutes.\n在登录页选择“忘记密码”。邮件中的重置链接在 15 分钟后失效。"
  },
  {
    "id": "returns.md#1",
    "source": "returns.md",
    "start_line": 1,
    "end_line": 3,
    "text": "# Returns and refunds / 退货与退款\nRequest a return within 30 days of delivery. Refunds go to the original payment method.\n签收后 30 天内可申请退货。退款将原路退回。"
  },
  {
    "id": "shipping.txt#1",
    "source": "shipping.txt",
    "start_line": 1,
    "end_line": 3,
    "text": "Track a shipment / 物流跟踪\nOpen Orders and select a shipment to find the tracking number. Standard shipping takes 3 to 5 days.\n在订单中选择包裹即可查询运单号。普通配送需要 3 至 5 天。"
  }
];
export const rank = query => search(corpus, query, 0.5).slice(0,3);
