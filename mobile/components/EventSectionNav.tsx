import { router } from 'expo-router';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { palette } from '@/lib/theme';

const sections = [
  { id: 'overview', label: 'Overview' },
  { id: 'live', label: 'Live Track' },
  { id: 'history', label: 'Run History' },
] as const;

type EventSection = typeof sections[number]['id'];

export function EventSectionNav({ eventId, active }: { eventId: string; active: EventSection }) {
  function select(section: EventSection) {
    if (section === active) return;
    if (section === 'overview') {
      router.dismissTo({ pathname: '/event/[id]', params: { id: eventId } });
      return;
    }
    const activity = { pathname: '/event-tools/[id]/[action]', params: { id: eventId, action: section } } as const;
    if (active === 'overview') router.push(activity);
    else router.replace(activity);
  }

  return <View accessibilityRole="tablist" style={styles.nav}>
    {sections.map(section => {
      const selected = active === section.id;
      return <Pressable key={section.id} accessibilityRole="tab" accessibilityState={{ selected }}
        onPress={() => select(section.id)} style={({ pressed }) => [styles.tab, selected && styles.selected, pressed && styles.pressed]}>
        <Text style={[styles.label, selected && styles.selectedLabel]}>{section.label}</Text>
      </Pressable>;
    })}
  </View>;
}

const styles = StyleSheet.create({
  nav: { flexDirection: 'row', borderBottomWidth: 1, borderBottomColor: palette.line, backgroundColor: palette.canvas },
  tab: { minHeight: 44, flex: 1, justifyContent: 'center', alignItems: 'center', paddingHorizontal: 4, paddingVertical: 8,
    borderBottomWidth: 2, borderBottomColor: 'transparent' },
  selected: { borderBottomColor: palette.accent },
  label: { color: palette.muted, fontSize: 14, fontWeight: '800', textAlign: 'center' },
  selectedLabel: { color: palette.ink },
  pressed: { backgroundColor: palette.surface },
});
