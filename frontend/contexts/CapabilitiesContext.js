'use client';

import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { readCapabilities } from '../services/capabilities';

const CapabilitiesContext = createContext(null);

export function CapabilitiesProvider({ initial, children }) {
  const [state, setState] = useState(initial);
  const active = useRef(null);

  const refresh = useCallback(async () => {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    const timeout = setTimeout(() => controller.abort(), 6000);
    try {
      const next = await readCapabilities(controller.signal);
      if (active.current === controller) setState(next);
    } finally {
      clearTimeout(timeout);
      if (active.current === controller) active.current = null;
    }
  }, []);

  useEffect(() => {
    const whenVisible = () => { if (!document.hidden) refresh(); };
    const offline = () => {
      active.current?.abort();
      active.current = null;
      setState({ connection: 'offline', data: null });
    };
    refresh();
    const timer = setInterval(whenVisible, 15000);
    document.addEventListener('visibilitychange', whenVisible);
    window.addEventListener('focus', refresh);
    window.addEventListener('online', refresh);
    window.addEventListener('offline', offline);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', whenVisible);
      window.removeEventListener('focus', refresh);
      window.removeEventListener('online', refresh);
      window.removeEventListener('offline', offline);
      active.current?.abort();
      active.current = null;
    };
  }, [refresh]);

  return <CapabilitiesContext.Provider value={{ ...state, refresh }}>{children}</CapabilitiesContext.Provider>;
}

export function useCapabilities() {
  return useContext(CapabilitiesContext);
}

export function featureUnavailable(state, feature) {
  return Boolean(state && (state.connection === 'offline' || state.data?.unavailable_features.includes(feature)));
}
