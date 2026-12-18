import { Pressable, StyleSheet, Text, View } from 'react-native';

import { Card, ui } from '@/components/ui';
import { calendarDays, dateFromValue, shiftMonth } from '@/lib/calendar';
import { eventDate } from '@/lib/format';
import { palette } from '@/lib/theme';

const weekdays = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const monthLabel = new Intl.DateTimeFormat('en-US', { month: 'long', year: 'numeric' });

export function MonthCalendar({ month, firstMonth, lastMonth, dayLabels, selectedDay, onMonthChange, onDaySelect }: {
  month: string;
  firstMonth: string;
  lastMonth: string;
  dayLabels: ReadonlyMap<string, string>;
  selectedDay?: string;
  onMonthChange: (month: string) => void;
  onDaySelect: (day: string) => void;
}) {
  return <Card style={styles.calendar}>
    <View style={ui.between}>
      <Text accessibilityRole="header" style={ui.title}>{monthLabel.format(dateFromValue(`${month}-01`))}</Text>
      <View style={styles.monthButtons}>
        <MonthButton label="Previous month" arrow="‹" disabled={month <= firstMonth} onPress={() => onMonthChange(shiftMonth(month, -1))} />
        <MonthButton label="Next month" arrow="›" disabled={month >= lastMonth} onPress={() => onMonthChange(shiftMonth(month, 1))} />
      </View>
    </View>
    <View style={styles.grid}>
      {weekdays.map(label => <Text key={label} style={[styles.column, styles.weekday]}>{label}</Text>)}
      {calendarDays(month).map(cell => {
        const label = cell.inMonth ? dayLabels.get(cell.value) : undefined;
        const selected = !!label && cell.value === selectedDay;
        return <View key={cell.value} style={styles.column}>
          {cell.inMonth ? <Pressable
            accessibilityRole="button"
            accessibilityLabel={`${eventDate(cell.value)}, ${label ?? 'unavailable'}`}
            accessibilityState={{ selected, disabled: !label }}
            disabled={!label}
            style={[styles.day, !!label && styles.available, selected && styles.selected]}
            onPress={() => onDaySelect(cell.value)}
          >
            <Text style={[styles.dayText, !!label && styles.accent]}>{cell.day}</Text>
            {label ? <View style={styles.dot} /> : null}
          </Pressable> : <View style={styles.day} />}
        </View>;
      })}
    </View>
  </Card>;
}

function MonthButton({ label, arrow, disabled, onPress }: { label: string; arrow: string; disabled: boolean; onPress: () => void }) {
  return <Pressable accessibilityRole="button" accessibilityLabel={label} accessibilityState={{ disabled }}
    disabled={disabled} onPress={onPress} style={[styles.monthButton, disabled && styles.inactive]}>
    <Text style={styles.monthArrow}>{arrow}</Text>
  </Pressable>;
}

const styles = StyleSheet.create({
  calendar: { padding: 10, gap: 9 },
  monthButtons: { flexDirection: 'row', gap: 4 },
  monthButton: { alignItems: 'center', justifyContent: 'center', width: 44, height: 44, borderRadius: 9, backgroundColor: palette.surfaceRaised },
  monthArrow: { color: palette.ink, fontSize: 24, lineHeight: 27 },
  inactive: { opacity: .45 },
  grid: { flexDirection: 'row', flexWrap: 'wrap' },
  column: { width: '14.28%', padding: 1 },
  weekday: { textAlign: 'center', color: palette.muted, fontSize: 11, fontWeight: '700', paddingVertical: 7 },
  day: { alignItems: 'center', justifyContent: 'center', minHeight: 44, gap: 3, borderRadius: 8, borderWidth: 1, borderColor: 'transparent' },
  dayText: { color: palette.muted, fontSize: 14, fontWeight: '700' },
  accent: { color: palette.accent },
  available: { backgroundColor: palette.surfaceRaised },
  selected: { borderColor: palette.accent, backgroundColor: palette.accentSoft },
  dot: { width: 4, height: 4, borderRadius: 2, backgroundColor: palette.accent },
});
