import { router, useFocusEffect } from 'expo-router';
import { useCallback, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { Button, Card, Empty, Loading, Screen, SectionTitle, ui } from '@/components/ui';
import { calendarDays, dateFromValue, shiftMonth } from '@/lib/calendar';
import { eventDate, money, timeLabel } from '@/lib/format';
import { palette } from '@/lib/theme';
import type { RentalAvailability, RentalSlot } from '@/lib/types';
import { useAuth } from '@/providers/AuthProvider';

const weekdays = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const monthLabel = new Intl.DateTimeFormat('en-US', { month: 'long', year: 'numeric' });

export default function RentalCalendarScreen() {
  const { account, api, loading } = useAuth();
  const [availability, setAvailability] = useState<RentalAvailability | null>(null);
  const [error, setError] = useState(false);
  const [reload, setReload] = useState(0);
  const [trackId, setTrackId] = useState<number>();
  const [selectedMonth, setSelectedMonth] = useState<string>();
  const [selectedDay, setSelectedDay] = useState<string>();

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
  const { today, rentals } = availability;
  const tracks = [...new Map(rentals.map(slot => [slot.track.id, slot.track])).values()];
  const track = tracks.find(item => item.id === trackId) ?? tracks[0];
  if (!track) return <Screen><Empty title="No open private days" detail="New times will appear as tracks publish them." /></Screen>;

  const trackSlots = rentals.filter(slot => slot.track.id === track.id);
  const earliestMonth = (today || trackSlots[0].date).slice(0, 7);
  const latestMonth = trackSlots[trackSlots.length - 1].date.slice(0, 7);
  const month = track.id === trackId && selectedMonth
    ? selectedMonth
    : trackSlots[0].date.slice(0, 7);
  const dateSlots = new Map<string, RentalSlot[]>();
  for (const slot of trackSlots) {
    if (!slot.date.startsWith(month)) continue;
    const daySlots = dateSlots.get(slot.date) ?? [];
    daySlots.push(slot);
    dateSlots.set(slot.date, daySlots);
  }
  const day = selectedDay && dateSlots.has(selectedDay) ? selectedDay : dateSlots.keys().next().value;
  const times = day ? dateSlots.get(day) ?? [] : [];

  function changeMonth(nextMonth: string) {
    setTrackId(track.id);
    setSelectedMonth(nextMonth);
    setSelectedDay(undefined);
  }

  return <Screen>
    <Text accessibilityRole="header" style={ui.title}>Track</Text>
    {tracks.length === 1 ? <Text style={ui.body}>{track.name}</Text> : <View style={styles.tracks}>
      {tracks.map(item => <Pressable
        key={item.id}
        accessibilityRole="button"
        accessibilityState={{ selected: item.id === track.id }}
        style={[styles.track, item.id === track.id && styles.selected]}
        onPress={() => {
          setSelectedDay(undefined);
          setSelectedMonth(undefined);
          setTrackId(item.id);
        }}
      ><Text style={[styles.choiceText, item.id === track.id && styles.accent]}>{item.name}</Text></Pressable>)}
    </View>}

    <Card style={styles.calendar}>
      <View style={ui.between}>
        <Text accessibilityRole="header" style={ui.title}>{monthLabel.format(dateFromValue(`${month}-01`))}</Text>
        <View style={styles.monthButtons}>
          <MonthButton label="Previous month" arrow="‹" disabled={month <= earliestMonth} onPress={() => changeMonth(shiftMonth(month, -1))} />
          <MonthButton label="Next month" arrow="›" disabled={month >= latestMonth} onPress={() => changeMonth(shiftMonth(month, 1))} />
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
    </Card> : <Empty title="No rental times this month" detail="Choose another month or track." />}
  </Screen>;
}

function MonthButton({ label, arrow, disabled, onPress }: { label: string; arrow: string; disabled: boolean; onPress: () => void }) {
  return <Pressable accessibilityRole="button" accessibilityLabel={label} disabled={disabled} onPress={onPress} style={[styles.monthButton, disabled && styles.inactive]}>
    <Text style={styles.monthArrow}>{arrow}</Text>
  </Pressable>;
}

const styles = StyleSheet.create({
  tracks: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  track: { minHeight: 44, paddingHorizontal: 12, justifyContent: 'center', backgroundColor: palette.surface, borderRadius: 8, borderWidth: 1, borderColor: palette.line },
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
  available: { backgroundColor: palette.navy },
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
