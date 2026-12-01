import { SCENARIO_API_BASE as API_BASE_URL } from '../lib/constants';

export async function readCapabilities(signal = AbortSignal.timeout(6000)) {
  let response;
  try {
    response = await fetch(`${API_BASE_URL.replace(/\/+$/, '')}/capabilities`, { cache: 'no-store', signal });
  } catch {
    return { connection: 'offline', data: null };
  }
  if (response.ok) {
    const data = await response.json().catch(() => null);
    if (data && Array.isArray(data.supported_features) && Array.isArray(data.unavailable_features)
        && typeof data.ai_configured === 'boolean' && Object.hasOwn(data, 'ai_available')) {
      return { connection: 'online', data };
    }
  }
  return { connection: 'unknown_features', data: null };
}
