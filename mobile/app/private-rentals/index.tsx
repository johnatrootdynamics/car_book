import { router, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { useCallback, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { RentalTrackList } from '@/components/RentalTrackList';
import { Button, Card, Empty, Loading, Screen, SectionTitle, ui } from '@/components/ui';
import { calendarDays, dateFromValue, dateValue, shiftMonth } from '@/lib/calendar';
import { eventDate, money, timeLabel } from '@/lib/format';
import { palette } from '@/lib/theme';
import type { RentalAvailability, RentalSlot } from '@/lib/types';
import { useAuth } from '@/providers/AuthProvider';

const weekdays = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const monthLabel = new Intl.DateTimeFormat('en-US', { month: 'long', year: 'numeric' });

export default function RentalCalendarScreen() {
  const { trackId, trackName } = useLocalSearchParams<{ trackId?: string; trackName?: string }>();
  const selectedTrackId = Number(trackId);
  const { account, api, loading } = useAuth();
  const [availability, setAvailability] = useState<RentalAvailability | null>(null);
  const [error, setError] = useState(false);
  const [reload, setReload] = useState(0);

  useFocusEffect(useCallback(() => {
    if (account?.type !== 'user') return;
    let active = true;
    setError(false);
    api<RentalAvailability>('/driver/events/private-rentals')
      .then(result => { if (active) setAvailability(result); })
      .catch(() => { if (active) setError(true); });
    return () => { active = false; };
  }, [account?.type, api, reload]));

  if (loading) return <Loading />;
  if (account?.type !== 'user') return <Screen><Empty title="Driver account required" detail="Sign in to browse private days." /></Screen>;
  if (error) return <Screen>
    <Empty title="Couldn’t load the rental calendar" detail="Try again to check current track availability." />
    <Button title="Try again" onPress={() => setReload(value => value + 1)} />
  </Screen>;
  if (!availability) return <Loading />;
  if (!Number.isSafeInteger(selectedTrackId) || selectedTrackId <= 0) {
    return <Screen><RentalTrackList rentals={availability.rentals} onSelect={track => router.setParams({
      trackId: String(track.id), trackName: track.name,
    })} /></Screen>;
  }

  const slots = availability.rentals.filter(slot => slot.track.id === selectedTrackId);
  return <TrackCalendar
    key={selectedTrackId}
    title={slots[0]?.track.name || trackName || 'Track availability'}
    today={availability.today}
    slots={slots}
  />;
}

function TrackCalendar({ title, today, slots }: { title: string; today: string; slots: RentalSlot[] }) {
  const [selectedMonth, setSelectedMonth] = useState<string>();
  const [selectedDay, setSelectedDay] = useState<string>();

  const currentMonth = (today || dateValue(new Date())).slice(0, 7);
  const firstMonth = slots[0]?.date.slice(0, 7) ?? currentMonth;
  const lastMonth = slots[slots.length - 1]?.date.slice(0, 7) ?? currentMonth;
  const month = selectedMonth && selectedMonth >= currentMonth && selectedMonth <= lastMonth ? selectedMonth : firstMonth;
  const dateSlots = new Map<string, RentalSlot[]>();
  for (const slot of slots) {
    if (!slot.date.startsWith(month)) continue;
    const daySlots = dateSlots.get(slot.date) ?? [];
    daySlots.push(slot);
    dateSlots.set(slot.date, daySlots);
  }
  const day = selectedDay && dateSlots.has(selectedDay) ? selectedDay : undefined;
  const times = day ? dateSlots.get(day) ?? [] : [];

  function changeMonth(nextMonth: string) {
    setSelectedMonth(nextMonth);
    setSelectedDay(undefined);
  }

  return <Screen>
    <Text accessibilityRole="header" style={ui.title}>{title}</Text>

    <Card style={styles.calendar}>
      <View style={ui.between}>
        <Text accessibilityRole="header" style={ui.title}>{monthLabel.format(dateFromValue(`${month}-01`))}</Text>
        <View style={styles.monthButtons}>
          <MonthButton label="Previous month" arrow="‹" disabled={month <= currentMonth} onPress={() => changeMonth(shiftMonth(month, -1))} />
          <MonthButton label="Next month" arrow="›" disabled={month >= lastMonth} onPress={() => changeMonth(shiftMonth(month, 1))} />
        </View>
      </View>
      <View style={styles.grid}>
        {weekdays.map(label => <Text key={label} style={[styles.column, styles.weekday]}>{label}</Text>)}
        {calendarDays(month).map(cell => {
          const available = cell.inMonth && dateSlots.has(cell.value);
          const selected = available && cell.value === day;
          return <View key={cell.value} style={styles.column}>
            {cell.inMonth ? <Pressable
              accessibilityRole="button"
              accessibilityLabel={`${eventDate(cell.value)}${available ? ', rental times available' : ', unavailable'}`}
              accessibilityState={{ selected, disabled: !available }}
              disabled={!available}
              style={[styles.day, available && styles.available, selected && styles.selected]}
              onPress={() => setSelectedDay(cell.value)}
            ><Text style={[styles.dayText, available && styles.accent]}>{cell.day}</Text>
              {available ? <View style={styles.dot} /> : null}
            </Pressable> : <View style={styles.day} />}
          </View>;
        })}
      </View>
    </Card>

    {day ? <SectionTitle title={eventDate(day)} /> : null}
    {times.length ? <Card style={styles.times}>
      {times.map((slot, index) => <Pressable
        key={slot.id}
        accessibilityRole="button"
        style={({ pressed }) => [styles.timeRow, index > 0 && styles.divider, pressed && styles.pressed]}
        onPress={() => router.push(`/private-rentals/checkout/${slot.id}`)}
      >
        <View style={styles.timeCopy}>
          <Text style={styles.choiceText}>{slot.name}</Text>
          <Text style={ui.body}>{timeLabel(slot.start_time)}–{timeLabel(slot.end_time)} · Up to {slot.driver_limit} {slot.driver_limit === 1 ? 'driver' : 'drivers'}</Text>
          {slot.status === 'held' ? <Text style={styles.held}>Checkout held</Text> : null}
        </View>
        <Text style={styles.accent}>{slot.price === 0 ? 'Free' : money(slot.price)} ›</Text>
      </Pressable>)}
    </Card> : dateSlots.size ? <Text style={ui.body}>Select an available date to see rental times.</Text>
      : <Empty title="No rental times this month" detail={slots.length ? 'Use the calendar arrows to check another month.' : 'New dates will appear here as the track publishes them.'} />}
  </Screen>;
}

function MonthButton({ label, arrow, disabled, onPress }: { label: string; arrow: string; disabled: boolean; onPress: () => void }) {
  return <Pressable accessibilityRole="button" accessibilityLabel={label} disabled={disabled} onPress={onPress} style={[styles.monthButton, disabled && styles.inactive]}>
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
  available: { backgroundColor: palette.surfaceRaised },
  selected: { borderColor: palette.accent, backgroundColor: palette.accentSoft },
  dot: { width: 4, height: 4, borderRadius: 2, backgroundColor: palette.accent },
  times: { paddingVertical: 0 },
  timeRow: { minHeight: 60, paddingVertical: 12, flexDirection: 'row', alignItems: 'center', gap: 8 },
  timeCopy: { flex: 1, gap: 3 },
  divider: { borderTopColor: palette.line, borderTopWidth: StyleSheet.hairlineWidth },
  choiceText: { color: palette.ink, fontWeight: '800' },
  accent: { color: palette.accent, fontWeight: '800' },
  held: { color: palette.warning, fontSize: 12, fontWeight: '700' },
  pressed: { opacity: .65 },
});
