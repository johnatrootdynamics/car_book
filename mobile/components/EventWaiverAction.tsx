import { router } from 'expo-router';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { ui } from '@/components/ui';
import { palette } from '@/lib/theme';

export function EventWaiverAction({ event }: { event: { id: number; waiver_status?: 'signed' | 'missing' | 'not_required' } }) {
  if (event.waiver_status !== 'signed' && event.waiver_status !== 'missing') return null;

  return <View style={styles.row}>
    {event.waiver_status === 'signed' ? <Text style={styles.signed}>✓ Waiver signed</Text> : <>
      <Text style={ui.body}>Driver waiver required</Text>
      <Pressable accessibilityRole="button" hitSlop={8} onPress={() =>
        router.push({ pathname: '/event/[id]/waiver', params: { id: String(event.id) } })}>
        <Text style={styles.action}>Sign waiver</Text>
      </Pressable>
    </>}
  </View>;
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 8, borderTopWidth: 1, borderTopColor: palette.line, paddingTop: 12, marginTop: 12 },
  action: { color: palette.accent, fontWeight: '800' },
  signed: { color: palette.green, fontWeight: '800' },
});
