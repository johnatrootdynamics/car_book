import DateTimePicker, { DateTimePickerChangeEvent } from '@react-native-community/datetimepicker';
import { useState } from 'react';
import { Modal, Platform, Pressable, StyleSheet, Text, View } from 'react-native';

import { Button } from '@/components/ui';
import { palette } from '@/lib/theme';

type PickerMode = 'date' | 'time';

export function NativeDateTimeField({
  label,
  value,
  mode,
  onChange,
  optional = false,
  minimumDate,
  maximumDate,
  minuteInterval = 30,
}: {
  label: string;
  value: Date | null;
  mode: PickerMode;
  onChange: (value: Date | null) => void;
  optional?: boolean;
  minimumDate?: Date;
  maximumDate?: Date;
  minuteInterval?: 1 | 30;
}) {
  const [open, setOpen] = useState(false);
  const selected = value || defaultValue(mode, minimumDate);
  const update = (_event: DateTimePickerChangeEvent, next: Date) => {
    if (Platform.OS !== 'ios') setOpen(false);
    onChange(next);
  };
  const done = () => {
    if (!value) onChange(selected);
    setOpen(false);
  };
  return <View style={styles.fieldGroup}>
    <View style={styles.labelRow}><Text style={styles.label}>{label}</Text>{optional ? <Text style={styles.optional}>Optional</Text> : null}</View>
    <Pressable onPress={() => setOpen(true)} style={({ pressed }) => [styles.pickerButton, pressed && styles.pressed]}>
      <Text style={[styles.pickerValue, !value && styles.placeholder]}>{value ? displayValue(value, mode) : mode === 'date' ? 'Choose a date' : 'Choose a time'}</Text>
      <Text style={styles.chevron}>›</Text>
    </Pressable>
    {optional && value ? <Pressable onPress={() => onChange(null)} style={styles.clearButton}><Text style={styles.clearText}>{mode === 'date' ? 'Clear date' : 'Clear time'}</Text></Pressable> : null}
    {open && Platform.OS !== 'ios' ? <DateTimePicker themeVariant="dark" value={selected} mode={mode} minuteInterval={mode === 'time' ? minuteInterval : undefined} minimumDate={minimumDate} maximumDate={maximumDate} onValueChange={update} onDismiss={() => setOpen(false)} /> : null}
    {Platform.OS === 'ios' ? <Modal visible={open} transparent animationType="fade" onRequestClose={() => setOpen(false)}>
      <Pressable style={styles.modalShade} onPress={() => setOpen(false)}>
        <Pressable style={styles.modalCard} onPress={event => event.stopPropagation()}>
          <View style={styles.modalHead}><Text style={styles.modalTitle}>{label}</Text><Pressable onPress={done}><Text style={styles.done}>Done</Text></Pressable></View>
          <DateTimePicker themeVariant="dark" value={selected} mode={mode} display={mode === 'date' ? 'inline' : 'spinner'} minuteInterval={mode === 'time' ? minuteInterval : undefined} minimumDate={minimumDate} maximumDate={maximumDate} accentColor={palette.accent} onValueChange={update} onDismiss={() => setOpen(false)} />
          <Button title="Use this selection" onPress={done} />
        </Pressable>
      </Pressable>
    </Modal> : null}
  </View>;
}

export function ChoiceChip({ label, selected, onPress }: { label: string; selected: boolean; onPress: () => void }) {
  return <Pressable onPress={onPress} style={({ pressed }) => [styles.chip, selected && styles.chipSelected, pressed && styles.pressed]}><Text style={[styles.chipText, selected && styles.chipTextSelected]}>{label}</Text></Pressable>;
}

function defaultValue(mode: PickerMode, minimumDate?: Date) {
  if (mode === 'date') return minimumDate || new Date();
  const value = new Date();
  value.setHours(9, 0, 0, 0);
  return value;
}

function displayValue(value: Date, mode: PickerMode) {
  return mode === 'date'
    ? value.toLocaleDateString('en-US', { weekday: 'short', month: 'long', day: 'numeric', year: 'numeric' })
    : value.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
}

const styles = StyleSheet.create({
  fieldGroup: { gap: 7 }, labelRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' }, label: { color: palette.ink, fontSize: 13, fontWeight: '800' }, optional: { color: palette.muted, fontSize: 11, fontWeight: '700' },
  pickerButton: { minHeight: 52, borderRadius: 13, borderWidth: 1, borderColor: palette.line, backgroundColor: palette.surface, paddingHorizontal: 15, flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' }, pickerValue: { color: palette.ink, fontSize: 15, fontWeight: '700', flex: 1 }, placeholder: { color: '#98A2B3', fontWeight: '500' }, chevron: { color: palette.accent, fontSize: 25, marginLeft: 10 },
  clearButton: { alignSelf: 'flex-start', paddingVertical: 2 }, clearText: { color: palette.accent, fontSize: 12, fontWeight: '800' }, pressed: { opacity: .65 },
  modalShade: { flex: 1, justifyContent: 'flex-end', backgroundColor: 'rgba(15, 23, 42, .42)' }, modalCard: { backgroundColor: palette.surface, borderTopLeftRadius: 26, borderTopRightRadius: 26, padding: 18, paddingBottom: 34, gap: 12 }, modalHead: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' }, modalTitle: { color: palette.ink, fontSize: 19, fontWeight: '900' }, done: { color: palette.accent, fontWeight: '900' },
  chip: { minHeight: 40, borderRadius: 999, borderWidth: 1, borderColor: palette.line, backgroundColor: palette.surface, paddingHorizontal: 14, alignItems: 'center', justifyContent: 'center' }, chipSelected: { borderColor: palette.accent, backgroundColor: palette.accentSoft }, chipText: { color: palette.muted, fontSize: 13, fontWeight: '800' }, chipTextSelected: { color: palette.accent },
});
