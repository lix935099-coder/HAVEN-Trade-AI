import { API_BASE_URL, SCENARIO_API_BASE } from '../lib/constants';

let tradeBase = API_BASE_URL;
if (typeof window !== 'undefined' && ['localhost', '127.0.0.1'].includes(window.location.hostname)) {
  const configured = new URL(tradeBase);
  if (['localhost', '127.0.0.1'].includes(configured.hostname)) {
    configured.hostname = window.location.hostname;
    tradeBase = configured.toString();
  }
}
const REQUEST_TIMEOUT_MS = 30000;
const MODEL_REQUEST_TIMEOUT_MS = 50000;
const TRADE_API = `${tradeBase.replace(/\/+$/, '')}/api/v3/trade`;

class TradeApiError extends Error {
  constructor(status, detail) {
    super(typeof detail === 'string' ? detail : `请求失败（HTTP ${status}）`);
    this.issues = Array.isArray(detail) ? detail : [];
    this.status = status;
  }
}

export async function workspaceRequest(path, { method = 'GET', body, signal } = {}) {
  const form = body instanceof FormData;
  const options = { method, signal };
  if (body !== undefined) {
    options.body = form ? body : JSON.stringify(body);
    if (!form) options.headers = { 'Content-Type': 'application/json' };
  }
  const isModelAnalysis = path === '/trade-ai/runs' && method === 'POST' && body?.mode === 'model';
  const isPolicySearch = path === '/trade-ai/policy-search' && method === 'POST';
  const isProviderTest = path === '/provider-config/test' && method === 'POST';
  const timeoutMs = isModelAnalysis || isPolicySearch || isProviderTest ? MODEL_REQUEST_TIMEOUT_MS : REQUEST_TIMEOUT_MS;
  const result = await tradeRequest(`/workspace${path}`, options, timeoutMs);
  if (typeof window !== 'undefined' && ['/auth/login', '/auth/logout', '/auth/password'].includes(path)) {
    window.dispatchEvent(new Event('haven-session-changed'));
  }
  return result;
}

export function saveEvidenceFile(file, filename) {
  const url = URL.createObjectURL(file);
  const release = URL.revokeObjectURL.bind(URL);
  const link = document.createElement('a');
  try {
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
  } finally {
    link.remove();
    setTimeout(() => release(url), 1000);
  }
}

function interrupted(code, timeoutMs) {
  const error = new Error(code === 'TIMEOUT'
    ? `请求超过 ${timeoutMs / 1000} 秒，已停止等待。服务端可能已完成保存，请刷新历史确认后再重试。`
    : '请求已取消，已停止等待。服务端可能已完成保存，请刷新历史确认。');
  error.code = code;
  return error;
}

// The deadline includes body decoding. Racing also isolates late responses from
// transports that fail to honour AbortSignal; write requests are never retried.
async function boundedRequest(path, options, read, timeoutMs = REQUEST_TIMEOUT_MS) {
  if (options.signal?.aborted) throw interrupted('CANCELLED');
  const controller = new AbortController();
  let rejectInterrupted;
  const interruption = new Promise((_, reject) => { rejectInterrupted = reject; });
  const stop = (code) => { rejectInterrupted(interrupted(code, timeoutMs)); controller.abort(); };
  const abort = () => stop('CANCELLED');
  options.signal?.addEventListener('abort', abort, { once: true });
  const timer = setTimeout(() => stop('TIMEOUT'), timeoutMs);
  try {
    const operation = (async () => {
      const preview = SCENARIO_API_BASE !== API_BASE_URL && (path.startsWith('/workspace/') || ['/calculate', '/policies', '/scenarios'].includes(path.split('?')[0]));
      const base = preview ? SCENARIO_API_BASE + '/api/v3/trade' : TRADE_API;
      const response = await fetch(`${base}${path}`, { credentials: 'include', ...options, signal: controller.signal });
      if (controller.signal.aborted) throw interrupted('CANCELLED');
      if (!response.ok) {
        const payload = await response.json().catch(() => null);
        const configLoad = path === '/workspace/provider-config' && (!options.method || options.method === 'GET');
        if (response.status === 401 && !configLoad && path.startsWith('/workspace') && path !== '/workspace/auth/login' && path !== '/workspace/auth/password' && typeof window !== 'undefined') {
          window.dispatchEvent(new Event('haven-session-changed'));
        }
        throw new TradeApiError(response.status, payload?.detail);
      }
      return read(response);
    })();
    return await Promise.race([interruption, operation]);
  } finally {
    clearTimeout(timer);
    options.signal?.removeEventListener('abort', abort);
  }
}

async function tradeRequest(path, options = {}, timeoutMs) {
  return boundedRequest(path, options, async (response) => {
    const payload = await response.json().catch(() => null);
    if (!payload) throw new Error('服务返回了无法读取的结果');
    return payload;
  }, timeoutMs);
}

export async function downloadSnapshot(snapshotId, format, signal, { workspace = true } = {}) {
  if (!['json', 'html', 'zip'].includes(format)) throw new Error('不支持的证据格式。');
  const prefix = workspace ? '/workspace' : '';
  const blob = await boundedRequest(`${prefix}/calculations/${encodeURIComponent(snapshotId)}/evidence?format=${format}`,
    { signal }, (response) => response.blob());
  if (signal?.aborted) throw interrupted('CANCELLED');
  saveEvidenceFile(blob, `haven-${snapshotId}.${format}`);
}

export async function downloadOfficialDocument(documentId, signal) {
  const blob = await boundedRequest(`/workspace/policy-data/documents/${encodeURIComponent(documentId)}/raw`,
    { signal }, (response) => response.blob());
  if (signal?.aborted) throw interrupted('CANCELLED');
  saveEvidenceFile(blob, `official-${documentId}.bin`);
}

/**
 * @param {import('../types/trade').CalculationRequest} request
 * @returns {Promise<import('../types/trade').CalculationResponse>}
 */
export function calculateTrade(request, { signal } = {}) {
  return tradeRequest('/calculate', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(request),
    signal,
  });
}

/**
 * @param {File} file
 * @returns {Promise<import('../types/trade').ImportResponse>}
 */
export function importTradeProducts(file, { signal } = {}) {
  const body = new FormData();
  body.append('file', file);
  return tradeRequest('/products/import', { method: 'POST', body, signal });
}


/**
 * @param {import('../types/trade').ScenarioRequest} request
 * @returns {Promise<import('../types/trade').ScenarioResponse>}
 */
export function simulateTradeScenarios(request, { signal } = {}) {
  return tradeRequest('/scenarios', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(request),
    signal,
  });
}
