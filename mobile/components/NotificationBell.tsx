import { router } from 'expo-router';
import { SymbolView } from 'expo-symbols';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { palette } from '@/lib/theme';
import { useAuth } from '@/providers/AuthProvider';
import { useNotifications } from '@/providers/NotificationsProvider';

export function NotificationBell() {
  const { account } = useAuth();
  const { inbox } = useNotifications();
  if (account?.type !== 'user' || account.must_change_password) return null;

  const unread = inbox?.unread_count ?? 0;
  return <Pressable accessibilityRole="button" accessibilityLabel={unread ? `Notifications, ${unread} unread` : 'Notifications'}
    onPress={() => router.push('/notifications')} style={({ pressed }) => [styles.button, pressed && styles.pressed]}>
    <SymbolView name={{ ios: unread ? 'bell.fill' : 'bell', android: 'notifications', web: 'notifications' }}
      tintColor={unread ? palette.accent : palette.ink} size={21} />
    {unread > 0 ? <View pointerEvents="none" accessible={false} style={styles.badge}>
      <Text style={styles.count}>{unread > 99 ? '99+' : unread}</Text>
    </View> : null}
  </Pressable>;
}

const styles = StyleSheet.create({
  button: { alignItems: 'center', justifyContent: 'center', width: 44, height: 44, borderRadius: 12, borderWidth: 1, borderColor: palette.line, backgroundColor: palette.surface },
  pressed: { opacity: .65 },
  badge: { position: 'absolute', right: -4, top: -4, minWidth: 19, paddingHorizontal: 3, height: 19, borderRadius: 10, alignItems: 'center', justifyContent: 'center', backgroundColor: palette.accent, borderWidth: 1, borderColor: palette.canvas },
  count: { fontSize: 10, fontWeight: '900', color: palette.canvas },
});
