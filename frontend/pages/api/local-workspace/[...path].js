import http from 'node:http';

export const config = { api: { bodyParser: false, externalResolver: true } };

export default function workspace(req, res) {
  const host = req.headers.host;
  const origin = req.headers.origin;
  const peer = req.socket.remoteAddress;
  if (!['127.0.0.1', '::1', '::ffff:127.0.0.1'].includes(peer) ||
      !['127.0.0.1:3017', 'localhost:3017'].includes(host) ||
      (origin && origin !== 'http://' + host) || req.headers['sec-fetch-site'] === 'cross-site' ||
      (!['GET', 'HEAD'].includes(req.method) && !origin)) {
    return res.status(403).json({ detail: '仅允许本机工作台访问。' });
  }
  const parts = req.query.path;
  if (!Array.isArray(parts) || !parts.every(p => /^[a-zA-Z0-9_-]+$/.test(p))) {
    return res.status(400).end();
  }
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(req.query)) {
    if (key !== 'path') for (const entry of [].concat(value)) query.append(key, entry);
  }
  const headers = {};
  for (const name of ['content-type','content-length','cookie','accept','if-match','idempotency-key']) {
    if (req.headers[name]) headers[name] = req.headers[name];
  }
  const upstream = http.request({
    hostname: '127.0.0.1', port: 8000, method: req.method, headers,
    path: '/api/v3/trade/workspace/' + parts.join('/') + '?' + query,
  }, response => {
    res.statusCode = response.statusCode;
    for (const name of ['content-type','content-disposition','set-cookie']) {
      if (response.headers[name]) res.setHeader(name,response.headers[name]);
    }
    res.setHeader('Cache-Control','no-store');
    response.pipe(res);
  });
  upstream.on('error', () => { if (!res.headersSent) res.status(502).json({ detail: '本机工作区后端未连接。' }); else res.end(); });
  res.on('close', () => upstream.destroy());
  req.pipe(upstream);
}
