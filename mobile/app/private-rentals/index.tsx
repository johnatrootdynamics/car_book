import { router, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { useCallback, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { MonthCalendar } from '@/components/MonthCalendar';
import { RentalTrackList } from '@/components/RentalTrackList';
import { Button, Card, Empty, Loading, Screen, SectionTitle, ui } from '@/components/ui';
import { dateValue } from '@/lib/calendar';
import { eventDate, money, timeLabel } from '@/lib/format';
import { palette } from '@/lib/theme';
import type { RentalAvailability, RentalSlot, TrackEvent } from '@/lib/types';
import { useAuth } from '@/providers/AuthProvider';

type RentalInvitation = { event: TrackEvent; host: { username: string } };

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
    return <Screen>
      <RentalInvitations />
      <RentalTrackList rentals={availability.rentals} onSelect={track => router.push({
        pathname: '/private-rentals',
        params: { trackId: String(track.id), trackName: track.name },
      })} />
    </Screen>;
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

    <MonthCalendar
      month={month}
      firstMonth={currentMonth}
      lastMonth={lastMonth}
      dayLabels={new Map([...dateSlots.keys()].map(value => [value, 'rental times available']))}
      selectedDay={day}
      onMonthChange={changeMonth}
      onDaySelect={setSelectedDay}
    />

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

function RentalInvitations() {
  const { api } = useAuth();
  const [invitations, setInvitations] = useState<RentalInvitation[]>([]);
  const [error, setError] = useState(false);
  const [reload, setReload] = useState(0);

  useFocusEffect(useCallback(() => {
    const controller = new AbortController();
    setError(false);
    api<{ invitations: RentalInvitation[] }>('/driver/private-rentals/invitations', { signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) setInvitations(result.invitations); })
      .catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [api, reload]));

  return <>
    {invitations.length ? <View style={ui.gap}>
      <SectionTitle title="Private day invitations" />
      <Card style={styles.times}>
        {invitations.map(({ event, host }, index) => <Pressable
          key={event.id}
          accessibilityRole="button"
          style={({ pressed }) => [styles.timeRow, index > 0 && styles.divider, pressed && styles.pressed]}
          onPress={() => router.push({
            pathname: '/private-rentals/invite/[token]', params: { token: String(event.id), source: 'account' },
          })}
        >
          <View style={styles.timeCopy}>
            <Text style={styles.choiceText}>{event.name}</Text>
            <Text style={ui.body}>{eventDate(event.date)} · {event.track.name} · From @{host.username}</Text>
          </View>
          <Text accessible={false} style={styles.accent}>›</Text>
        </Pressable>)}
      </Card>
    </View> : null}
    {error ? <Button title="Retry loading invitations" tone="secondary" onPress={() => setReload(value => value + 1)} /> : null}
  </>;
}

const styles = StyleSheet.create({
  times: { paddingVertical: 0 },
  timeRow: { minHeight: 60, paddingVertical: 12, flexDirection: 'row', alignItems: 'center', gap: 8 },
  timeCopy: { flex: 1, gap: 3 },
  divider: { borderTopColor: palette.line, borderTopWidth: StyleSheet.hairlineWidth },
  choiceText: { color: palette.ink, fontWeight: '800' },
  accent: { color: palette.accent, fontWeight: '800' },
  held: { color: palette.warning, fontSize: 12, fontWeight: '700' },
  pressed: { opacity: .65 },
});
