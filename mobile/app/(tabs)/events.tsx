import { router, useFocusEffect } from 'expo-router';
import { useCallback, useState } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from 'react-native';

import { RentalTrackList } from '@/components/RentalTrackList';
import { Button, Card, Empty, Screen, SectionTitle } from '@/components/ui';
import { money, timeLabel } from '@/lib/format';
import { palette } from '@/lib/theme';
import type { RentalAvailability, RentalSlot, TrackEvent } from '@/lib/types';
import { useAuth } from '@/providers/AuthProvider';

const eventViews = [
  { id: 'public', label: 'Public events' },
  { id: 'private', label: 'Private days' },
  { id: 'mine', label: 'My events' },
] as const;

type EventView = typeof eventViews[number]['id'];
type RentalInvitation = { event: TrackEvent; host: { username: string } };
const dateBadge = new Intl.DateTimeFormat('en-US', { day: 'numeric', month: 'short', timeZone: 'UTC' });
const weekday = new Intl.DateTimeFormat('en-US', { weekday: 'short', timeZone: 'UTC' });

export default function EventsScreen() {
  const { account, api } = useAuth();
  const [view, setView] = useState<EventView>('public');
  const [events, setEvents] = useState<TrackEvent[] | null>(null);
  const [rentals, setRentals] = useState<RentalSlot[] | null>(null);
  const [invitations, setInvitations] = useState<RentalInvitation[]>([]);
  const [invitationError, setInvitationError] = useState(false);
  const [eventError, setEventError] = useState(false);
  const [rentalError, setRentalError] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const accountType = account?.type;
  const driver = accountType === 'user';
  const office = accountType === 'employee' && account?.role === 'office_staff';
  const privateView = view === 'private';
  const browsingRentals = driver && privateView;

  useFocusEffect(useCallback(() => {
    if (accountType !== 'employee' && !driver) return;
    let active = true;
    setEventError(false);
    api<{ events: TrackEvent[] }>(accountType === 'employee' ? '/staff/events' : '/driver/events?include_past=1')
      .then(body => { if (active) setEvents(body.events); })
      .catch(() => { if (active) setEventError(true); });
    return () => { active = false; };
  }, [accountType, api, driver, refresh]));

  useFocusEffect(useCallback(() => {
    if (!browsingRentals) return;
    let active = true;
    setRentalError(false);
    api<RentalAvailability>('/driver/events/private-rentals')
      .then(body => { if (active) setRentals(body.rentals); })
      .catch(() => { if (active) setRentalError(true); });
    return () => { active = false; };
  }, [api, browsingRentals, refresh]));

  useFocusEffect(useCallback(() => {
    if (!driver) return;
    let active = true;
    setInvitationError(false);
    api<{ invitations: RentalInvitation[] }>('/driver/private-rentals/invitations')
      .then(body => { if (active) setInvitations(body.invitations); })
      .catch(() => { if (active) setInvitationError(true); });
    return () => { active = false; };
  }, [api, driver, refresh, view]));

  if (accountType !== 'employee' && !driver) return null;

  const myEvents = view === 'mine';
  const visibleEvents = events?.filter(event => myEvents
    ? event.has_event_access
    : event.type === view && !event.is_past) ?? [];
  const upcoming = visibleEvents.filter(event => !event.is_past);
  const past = visibleEvents.filter(event => event.is_past).reverse();
  const invitationCount = driver ? invitations.length : 0;
  const tabs = <View accessibilityRole="tablist" style={styles.tabs}>
    {eventViews.filter(option => driver || option.id !== 'mine').map(option => <Pressable
      key={option.id}
      accessibilityRole="tab"
      accessibilityLabel={option.id === 'private' && invitationCount ? `${option.label}, ${invitationCount} pending invitations` : option.label}
      accessibilityState={{ selected: option.id === view }}
      onPress={() => setView(option.id)}
      style={({ pressed }) => [styles.tab, option.id === view && styles.tabSelected, pressed && styles.pressed]}
    >
      <Text style={[styles.tabText, option.id === view && styles.tabTextSelected]}>{option.label}</Text>
      {option.id === 'private' && invitationCount ? <Text style={styles.invitationBadge}>{invitationCount}</Text> : null}
    </Pressable>)}
  </View>;

  return <Screen header={tabs}>
    {office ? <View style={styles.section}>
      {!privateView ? <View style={styles.eventActions}>
        <View style={styles.eventAction}><Button title="Calendar" tone="secondary" onPress={() => router.push({ pathname: '/event-planning/rentals', params: { view: 'events' } })} /></View>
        <View style={styles.eventAction}><Button title="Create event" onPress={() => router.push('/event-planning/new')} /></View>
      </View> : null}
      <Pressable
        accessibilityRole="button"
        onPress={() => router.push('/event-planning/rentals')}
        style={({ pressed }) => [styles.tool, pressed && styles.pressed]}
      >
        <Text style={styles.toolLabel}>Set private day availability</Text>
        <Text style={styles.arrow} accessible={false}>›</Text>
      </Pressable>
    </View> : null}

    {browsingRentals ? <>
      {invitations.length ? <View style={styles.section}>
        <SectionTitle title="Private day invitations" />
        <Card style={styles.list}>
          {invitations.map(({ event, host }, index) => <ScheduleRow
            key={event.id}
            date={event.date}
            title={event.name}
            details={`${event.track.name} · From @${host.username}`}
            divided={index > 0}
            onPress={() => router.push({ pathname: '/private-rentals/invite/[token]', params: { token: String(event.id), source: 'account' } })}
          />)}
        </Card>
      </View> : null}
      {invitationError ? <Button title="Retry loading invitations" tone="secondary" onPress={() => setRefresh(value => value + 1)} /> : null}
      {rentalError ? <View style={styles.section}>
        <Empty title="Couldn’t load tracks" detail="Try again to check private rental availability." />
        <Button title="Try again" tone="secondary" onPress={() => setRefresh(value => value + 1)} />
      </View> : rentals ? <RentalTrackList rentals={rentals} onSelect={track => router.push({
        pathname: '/private-rentals', params: { trackId: track.id, trackName: track.name },
      })} />
        : <ActivityIndicator color={palette.accent} accessibilityLabel="Loading private days" />}
    </> : eventError ? <View style={styles.section}>
      <Empty title="Couldn’t load events" detail="Try again to refresh the schedule." />
      <Button title="Try again" tone="secondary" onPress={() => setRefresh(value => value + 1)} />
    </View> : events ? visibleEvents.length ? <>
      {upcoming.length ? <View style={styles.section}>
        {myEvents ? <SectionTitle title="Upcoming" /> : null}
        <EventList events={upcoming} driver={driver} />
      </View> : null}
      {past.length ? <View style={styles.section}>
        <SectionTitle title="Past events" />
        <EventList events={past} driver={driver} />
      </View> : null}
    </> : <Empty
      title={myEvents ? 'No confirmed events yet' : privateView ? 'No private days scheduled' : 'No public events scheduled'}
      detail={myEvents ? 'Your purchased tickets, private bookings, and accepted invitations will appear here.' : privateView ? 'Booked private days will appear here.' : 'Upcoming public events will appear here.'}
    /> : <ActivityIndicator color={palette.accent} accessibilityLabel="Loading events" />}
  </Screen>;
}

function EventList({ events, driver }: { events: TrackEvent[]; driver: boolean }) {
  return <Card style={styles.list}>
    {events.map((event, index) => <ScheduleRow
      key={event.id}
      date={event.date}
      title={event.name}
      details={[event.track.name, event.track.location].filter(Boolean).join(' · ')}
      extra={event.start_time ? `${timeLabel(event.start_time)}${event.end_time ? `–${timeLabel(event.end_time)}` : ''}` : undefined}
      price={driver && !event.has_event_access ? `Driver ${money(event.prices.driver)}` : undefined}
      status={driver ? event.ticket_status : undefined}
      owned={event.has_event_access}
      divided={index > 0}
      onPress={() => router.push(`/event/${event.id}`)}
    />)}
  </Card>;
}

function ScheduleRow({ date, title, details, extra, price, status, owned, divided, onPress }: {
  date: string;
  title: string;
  details: string;
  extra?: string;
  price?: string;
  status?: string;
  owned?: boolean;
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
        {status ? <Text style={[styles.status, owned && styles.booked]}>{status}</Text> : null}
      </View> : null}
    </View>
    <Text style={styles.arrow} accessible={false}>›</Text>
  </Pressable>;
}

const styles = StyleSheet.create({
  tabs: { flexDirection: 'row', padding: 3, gap: 4, backgroundColor: palette.surface, borderColor: palette.line, borderWidth: 1, borderRadius: 14 },
  tab: { flex: 1, minHeight: 44, padding: 8, flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 6, borderRadius: 10 },
  tabSelected: { backgroundColor: palette.accentSoft },
  tabText: { flexShrink: 1, color: palette.muted, fontSize: 14, fontWeight: '800', textAlign: 'center' },
  tabTextSelected: { color: palette.accent },
  invitationBadge: { color: palette.canvas, backgroundColor: palette.accent, fontSize: 11, lineHeight: 16, minWidth: 16, paddingHorizontal: 4, borderRadius: 8, overflow: 'hidden', fontWeight: '900', textAlign: 'center' },
  section: { gap: 8 },
  eventActions: { flexDirection: 'row', gap: 8 },
  eventAction: { flex: 1 },
  tool: { minHeight: 44, flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8, paddingHorizontal: 13, paddingVertical: 6, borderRadius: 8, backgroundColor: palette.accentSoft },
  toolLabel: { flexShrink: 1, color: palette.accent, fontSize: 14, fontWeight: '800' },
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
  status: { color: palette.muted, fontSize: 12, fontWeight: '800' },
  booked: { color: palette.green, backgroundColor: palette.greenSoft, paddingHorizontal: 7, paddingVertical: 4, borderRadius: 7 },
  arrow: { color: palette.accent, fontSize: 25 },
  pressed: { opacity: .65 },
});
