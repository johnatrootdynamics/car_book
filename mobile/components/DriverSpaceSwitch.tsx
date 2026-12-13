import { useRef } from 'react';
import { PanResponder, Pressable, StyleSheet, Text, View } from 'react-native';

import { palette } from '@/lib/theme';

export type DriverSpace = 'track' | 'social';

const spaces: { value: DriverSpace; label: string }[] = [
  { value: 'track', label: 'Track' },
  { value: 'social', label: 'Social' },
];

export function DriverSpaceSwitch({ active, onChange }: { active: DriverSpace; onChange: (space: DriverSpace) => void }) {
  const activeRef = useRef(active);
  const onChangeRef = useRef(onChange);
  activeRef.current = active;
  onChangeRef.current = onChange;

  const isHorizontalSwipe = (_: unknown, gesture: { dx: number; dy: number }) => Math.abs(gesture.dx) > 12 && Math.abs(gesture.dx) > Math.abs(gesture.dy) * 1.35;

  const panResponder = useRef(PanResponder.create({
    onMoveShouldSetPanResponder: isHorizontalSwipe,
    onMoveShouldSetPanResponderCapture: isHorizontalSwipe,
    onPanResponderRelease: (_, gesture) => {
      if (Math.abs(gesture.dx) < 42 || Math.abs(gesture.dx) < Math.abs(gesture.dy) * 1.25) return;
      if (gesture.dx < 0 && activeRef.current === 'track') onChangeRef.current('social');
      if (gesture.dx > 0 && activeRef.current === 'social') onChangeRef.current('track');
    },
    onPanResponderTerminationRequest: () => true,
  })).current;

  return <View accessibilityRole="tablist" style={styles.switch} {...panResponder.panHandlers}>
    {spaces.map(space => {
      const selected = active === space.value;
      return <Pressable
        key={space.value}
        accessibilityRole="tab"
        accessibilityState={{ selected }}
        onPress={() => onChange(space.value)}
        style={({ pressed }) => [styles.option, pressed && styles.pressed]}
      >
        <View style={[styles.pill, selected && styles.pillActive]}>
          <Text style={[styles.label, selected && styles.labelActive]}>{space.label}</Text>
        </View>
      </Pressable>;
    })}
  </View>;
}

const styles = StyleSheet.create({
  switch: { alignSelf: 'flex-start', flexDirection: 'row', paddingHorizontal: 3, borderRadius: 999, borderWidth: 1, borderColor: palette.line, backgroundColor: palette.surface },
  option: { minWidth: 64, minHeight: 44, paddingVertical: 4, justifyContent: 'center' },
  pill: { borderRadius: 999, paddingHorizontal: 12, paddingVertical: 8, alignItems: 'center' },
  pillActive: { backgroundColor: palette.accentSoft },
  label: { color: palette.muted, fontSize: 13, fontWeight: '800' },
  labelActive: { color: palette.accent },
  pressed: { opacity: .68 },
});
