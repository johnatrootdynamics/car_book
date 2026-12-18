import { createContext, type PropsWithChildren, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { AppState } from 'react-native';

import { useAuth } from '@/providers/AuthProvider';

export type DriverNotification = {
  id: number;
  kind: 'private_day_invite';
  read: boolean;
  host_name: string;
  event_name: string;
  event_date: string;
  track_name: string;
};

type Inbox = { unread_count: number; notifications: DriverNotification[] };
type Snapshot = { userId: number; inbox?: Inbox; error?: string };
type Options = {
  inbox?: Inbox;
  error?: string;
  refresh: () => Promise<void>;
  open: (id: number) => Promise<number>;
};

const NotificationsContext = createContext<Options | null>(null);

export function NotificationsProvider({ children }: PropsWithChildren) {
  const { account, api } = useAuth();
  const userId = account?.type === 'user' && !account.must_change_password ? account.id : undefined;
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const inFlight = useRef<AbortController | null>(null);

  const refresh = useCallback(async () => {
    if (userId === undefined || inFlight.current) return;
    const controller = new AbortController();
    inFlight.current = controller;
    try {
      const inbox = await api<Inbox>('/driver/notifications', { signal: controller.signal });
      if (!controller.signal.aborted) setSnapshot({ userId, inbox });
    } catch (caught) {
      if (controller.signal.aborted) return;
      setSnapshot(current => ({
        userId,
        inbox: current?.userId === userId ? current.inbox : undefined,
        error: caught instanceof Error ? caught.message : 'Could not load notifications.',
      }));
    } finally {
      if (inFlight.current === controller) inFlight.current = null;
    }
  }, [api, userId]);

  useEffect(() => {
    if (userId === undefined) {
      setSnapshot(undefined);
      return;
    }
    const tick = () => { if (AppState.currentState !== 'background' && AppState.currentState !== 'inactive') void refresh(); };
    const subscription = AppState.addEventListener('change', status => {
      if (status === 'active') tick();
    });
    const interval = setInterval(tick, 8000);
    tick();
    return () => {
      clearInterval(interval);
      subscription.remove();
      inFlight.current?.abort();
      inFlight.current = null;
    };
  }, [refresh, userId]);

  const open = useCallback(async (id: number) => {
    const result = await api<{ event_id: number; unread_count: number }>(`/driver/notifications/${id}/open`, { method: 'POST' });
    inFlight.current?.abort();
    inFlight.current = null;
    setSnapshot(current => current && current.userId === userId && current.inbox ? {
      userId: current.userId,
      inbox: { unread_count: result.unread_count, notifications: current.inbox.notifications.map(item =>
        item.id === id ? { ...item, read: true } : item) },
    } : current);
    void refresh();
    return result.event_id;
  }, [api, refresh, userId]);

  const current = snapshot?.userId === userId ? snapshot : undefined;
  return <NotificationsContext.Provider value={{ inbox: current?.inbox, error: current?.error, refresh, open }}>
    {children}
  </NotificationsContext.Provider>;
}

export function useNotifications() {
  const context = useContext(NotificationsContext);
  if (!context) throw new Error('NotificationsProvider is required');
  return context;
}
