import { Redirect, router, useFocusEffect } from 'expo-router';
import { SymbolView } from 'expo-symbols';
import { useCallback, useRef, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { Button, Card, Empty, Loading, Screen, ui } from '@/components/ui';
import { eventDate } from '@/lib/format';
import { palette } from '@/lib/theme';
import { useAuth } from '@/providers/AuthProvider';
import { useNotifications } from '@/providers/NotificationsProvider';

export default function NotificationsScreen() {
  const { account, loading } = useAuth();
  const { inbox, error, refresh, open } = useNotifications();
  const [opening, setOpening] = useState<number>();
  const [openError, setOpenError] = useState('');
  const pending = useRef(false);

  useFocusEffect(useCallback(() => { void refresh(); }, [refresh]));

  async function openInvite(id: number) {
    if (pending.current) return;
    pending.current = true;
    setOpening(id);
    setOpenError('');
    try {
      const eventId = await open(id);
      router.push({ pathname: '/private-rentals/invite/[token]', params: { token: String(eventId), source: 'account' } });
    } catch (caught) {
      setOpenError(caught instanceof Error ? caught.message : 'Could not open this invitation.');
      void refresh();
    } finally {
      pending.current = false;
      setOpening(undefined);
    }
  }

  if (loading || (account?.type === 'user' && !account.must_change_password && !inbox && !error)) return <Loading />;
  if (!account) return <Redirect href="/login" />;
  if (account.must_change_password) return <Redirect href="/change-password" />;
  if (account.type !== 'user') return <Screen><Empty title="Driver account required" detail="Private day invitations are sent to drivers." /></Screen>;

  return <Screen>
    {error || openError ? <Text accessibilityRole="alert" style={styles.error}>{openError || error}</Text> : null}
    {!inbox ? <Button title="Retry" tone="secondary" onPress={() => void refresh()} /> : inbox.notifications.length ? (
      <Card style={styles.list}>
        {inbox.notifications.map((item, index) => <Pressable key={item.id}
          accessibilityRole="button" accessibilityState={{ disabled: opening !== undefined, busy: opening === item.id }}
          disabled={opening !== undefined} onPress={() => void openInvite(item.id)}
          style={({ pressed }) => [styles.row, index > 0 && styles.divider, !item.read && styles.unread, pressed && styles.pressed]}>
          <View style={styles.icon}><SymbolView name={{ ios: 'calendar', android: 'calendar_month', web: 'calendar_month' }}
            tintColor={palette.accent} size={21} /></View>
          <View style={styles.copy}>
            <Text style={styles.name}>{item.event_name}</Text>
            <Text style={ui.body}>{item.host_name} invited you to a private day.</Text>
            <Text style={styles.meta}>{item.track_name} · {eventDate(item.event_date)}</Text>
          </View>
          {!item.read ? <Text style={styles.newLabel}>New</Text> : <Text style={styles.chevron} accessible={false}>›</Text>}
        </Pressable>)}
      </Card>
    ) : <Empty title="You’re all caught up" detail="Private day invitations will appear here." />}
  </Screen>;
}

const styles = StyleSheet.create({
  list: { padding: 0, overflow: 'hidden' },
  row: { flexDirection: 'row', alignItems: 'center', gap: 11, padding: 14, minHeight: 78 },
  divider: { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: palette.line },
  unread: { backgroundColor: palette.navy },
  pressed: { opacity: .7 },
  copy: { flex: 1, gap: 2 },
  name: { color: palette.ink, fontWeight: '800', fontSize: 15 },
  icon: { width: 38, height: 38, borderRadius: 8, backgroundColor: palette.accentSoft, alignItems: 'center', justifyContent: 'center' },
  meta: { color: palette.muted, fontSize: 12 },
  newLabel: { color: palette.accent, fontSize: 12, fontWeight: '800' },
  chevron: { color: palette.muted, fontSize: 23 },
  error: { color: palette.red },
});
