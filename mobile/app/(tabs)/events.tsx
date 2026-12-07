import { router, useFocusEffect } from 'expo-router';
import { useCallback, useState } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from 'react-native';

import { Button, Card, Empty, Screen, SectionTitle } from '@/components/ui';
import { money, timeLabel } from '@/lib/format';
import { palette } from '@/lib/theme';
import type { RentalAvailability, RentalSlot, TrackEvent } from '@/lib/types';
import { useAuth } from '@/providers/AuthProvider';

const eventViews = [
  { id: 'public', label: 'Public events' },
  { id: 'private', label: 'Private days' },
] as const;

type EventView = typeof eventViews[number]['id'];
const dateBadge = new Intl.DateTimeFormat('en-US', { day: 'numeric', month: 'short', timeZone: 'UTC' });
const weekday = new Intl.DateTimeFormat('en-US', { weekday: 'short', timeZone: 'UTC' });

export default function EventsScreen() {
  const { account, api } = useAuth();
  const [view, setView] = useState<EventView>('public');
  const [events, setEvents] = useState<TrackEvent[] | null>(null);
  const [rentals, setRentals] = useState<RentalSlot[] | null>(null);
  const [eventError, setEventError] = useState(false);
  const [rentalError, setRentalError] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const accountType = account?.type;
  const driver = accountType === 'user';
  const office = accountType === 'employee' && account?.role === 'office_staff';

  useFocusEffect(useCallback(() => {
    if (accountType !== 'employee' && accountType !== 'user') return;
    let active = true;
    setEventError(false);
    api<{ events: TrackEvent[] }>(accountType === 'employee' ? '/staff/events' : '/driver/events')
      .then(body => { if (active) setEvents(body.events); })
      .catch(() => { if (active) setEventError(true); });
    return () => { active = false; };
  }, [accountType, api, refresh]));

  useFocusEffect(useCallback(() => {
    if (!driver || view !== 'private') return;
    let active = true;
    setRentalError(false);
    api<RentalAvailability>('/driver/events/private-rentals')
      .then(body => { if (active) setRentals(body.rentals); })
      .catch(() => { if (active) setRentalError(true); });
    return () => { active = false; };
  }, [api, driver, refresh, view]));

  if (accountType !== 'employee' && !driver) return null;

  const visibleEvents = events?.filter(event => event.type === view) ?? [];
  const privateView = view === 'private';
  const tabs = <View accessibilityRole="tablist" style={styles.tabs}>
    {eventViews.map(option => <Pressable
      key={option.id}
      accessibilityRole="tab"
      accessibilityState={{ selected: option.id === view }}
      onPress={() => setView(option.id)}
      style={({ pressed }) => [styles.tab, option.id === view && styles.tabSelected, pressed && styles.pressed]}
    >
      <Text style={[styles.tabText, option.id === view && styles.tabTextSelected]}>{option.label}</Text>
    </Pressable>)}
  </View>;

  return <Screen header={tabs}>
    {office ? <Pressable
      accessibilityRole="button"
      onPress={() => router.push(privateView ? '/event-planning/rentals' : '/event-planning/new')}
      style={({ pressed }) => [styles.tool, pressed && styles.pressed]}
    >
      <Text style={styles.toolLabel}>{privateView ? 'Manage rental availability' : 'Create event'}</Text>
      <Text style={styles.arrow} accessible={false}>›</Text>
    </Pressable> : null}

    {driver && privateView ? <>
      <Button title="Browse rental calendar" tone="secondary" onPress={() => router.push('/private-rentals')} />
      {rentalError ? <Empty title="Couldn’t load rental availability" detail="Open the rental calendar to try again." />
      : rentals?.length ? <View style={styles.section}>
        <SectionTitle title="Available to book" />
        <Card style={styles.list}>
          {rentals.map((slot, index) => <ScheduleRow
              key={slot.id}
              date={slot.date}
              title={slot.name}
              details={`${slot.track.name} · ${timeLabel(slot.start_time)}–${timeLabel(slot.end_time)}`}
              extra={`Up to ${slot.driver_limit} driver${slot.driver_limit === 1 ? '' : 's'}`}
              price={money(slot.price)}
              status={slot.status === 'held' ? 'Checkout held' : undefined}
              divided={index > 0}
              onPress={() => router.push(`/private-rentals/checkout/${slot.id}`)}
            />)}
        </Card>
      </View> : rentals ? <Empty title="No open private days" detail="New rental times appear here as tracks publish them." />
        : <ActivityIndicator color={palette.accent} accessibilityLabel="Loading private days" />}
    </> : null}

    {eventError ? <View style={styles.section}>
      <Empty title="Couldn’t load events" detail="Try again to refresh the schedule." />
      <Button title="Try again" tone="secondary" onPress={() => setRefresh(value => value + 1)} />
    </View> : events ? visibleEvents.length ? <View style={styles.section}>
      {driver && privateView ? <SectionTitle title="Your booked days" /> : null}
      <Card style={styles.list}>
        {visibleEvents.map((event, index) => <ScheduleRow
          key={event.id}
          date={event.date}
          title={event.name}
          details={[event.track.name, event.track.location].filter(Boolean).join(' · ')}
          extra={event.start_time ? `${timeLabel(event.start_time)}${event.end_time ? `–${timeLabel(event.end_time)}` : ''}` : undefined}
          price={driver && !privateView ? `Driver ${money(event.prices.driver)}` : undefined}
          status={driver ? event.has_driver_ticket ? 'Booked' : event.availability?.driver?.sold_out ? 'Driver sold out' : undefined : undefined}
          divided={index > 0}
          onPress={() => router.push(`/event/${event.id}`)}
        />)}
      </Card>
    </View> : !driver || !privateView ? <Empty
      title={privateView ? 'No private days scheduled' : 'No public events scheduled'}
      detail={privateView ? 'Booked private days will appear here.' : 'Upcoming public events will appear here.'}
    /> : null : <ActivityIndicator color={palette.accent} accessibilityLabel="Loading events" />}
  </Screen>;
}

function ScheduleRow({ date, title, details, extra, price, status, divided, onPress }: {
  date: string;
  title: string;
  details: string;
  extra?: string;
  price?: string;
  status?: string;
  divided: boolean;
  onPress: () => void;
}) {
  const day = new Date(`${date}T12:00:00Z`);
  return <Pressable
    accessibilityRole="button"
    onPress={onPress}
    style={({ pressed }) => [styles.row, divided && styles.divider, pressed && styles.pressed]}
  >
    <View style={styles.date}>
      <Text style={styles.dateDay}>{dateBadge.format(day)}</Text>
      <Text style={styles.meta}>{weekday.format(day)}</Text>
    </View>
    <View style={styles.copy}>
      <Text style={styles.title}>{title}</Text>
      <Text style={styles.meta}>{details}</Text>
      {extra ? <Text style={styles.meta}>{extra}</Text> : null}
      {price || status ? <View style={styles.rowFooter}>
        {price ? <Text style={styles.price}>{price}</Text> : null}
        {status ? <Text style={[styles.status, status === 'Booked' && styles.booked]}>{status}</Text> : null}
      </View> : null}
    </View>
    <Text style={styles.arrow} accessible={false}>›</Text>
  </Pressable>;
}

const styles = StyleSheet.create({
  tabs: { flexDirection: 'row', padding: 3, gap: 4, backgroundColor: palette.surface, borderColor: palette.line, borderWidth: 1, borderRadius: 14 },
  tab: { flex: 1, minHeight: 44, padding: 8, alignItems: 'center', justifyContent: 'center', borderRadius: 10 },
  tabSelected: { backgroundColor: palette.accentSoft },
  tabText: { color: palette.muted, fontSize: 14, fontWeight: '800', textAlign: 'center' },
  tabTextSelected: { color: palette.accent },
  section: { gap: 8 },
  tool: { minHeight: 44, flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', paddingHorizontal: 13, borderRadius: 8, backgroundColor: palette.accentSoft },
  toolLabel: { color: palette.accent, fontSize: 14, fontWeight: '800' },
  list: { paddingVertical: 0, paddingHorizontal: 12 },
  row: { minHeight: 76, flexDirection: 'row', alignItems: 'center', gap: 11, paddingVertical: 10 },
  divider: { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: palette.line },
  date: { minWidth: 55, paddingVertical: 7, paddingHorizontal: 5, borderRadius: 8, backgroundColor: palette.accentSoft, gap: 2, alignItems: 'center' },
  dateDay: { color: palette.accent, fontSize: 13, fontWeight: '900' },
  copy: { flex: 1, gap: 3 },
  title: { color: palette.ink, fontSize: 16, fontWeight: '800' },
  meta: { color: palette.muted, fontSize: 12 },
  rowFooter: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', columnGap: 8, rowGap: 2, marginTop: 2 },
  price: { color: palette.ink, fontSize: 12, fontWeight: '800' },
  status: { color: palette.accent, fontSize: 12, fontWeight: '800' },
  booked: { color: palette.green },
  arrow: { color: palette.accent, fontSize: 25 },
  pressed: { opacity: .65 },
});
