import { router, useFocusEffect } from 'expo-router';
import { SymbolView } from 'expo-symbols';
import { useCallback, useState } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from 'react-native';

import { MonthCalendar } from '@/components/MonthCalendar';
import { Button, Card, Empty, Field, Screen, SectionTitle } from '@/components/ui';
import { dateValue } from '@/lib/calendar';
import { eventDate, money, timeLabel } from '@/lib/format';
import { palette } from '@/lib/theme';
import type { TrackEvent } from '@/lib/types';
import { useAuth } from '@/providers/AuthProvider';

const driverViews = [
  { id: 'mine', label: 'My events' },
  { id: 'explore', label: 'Explore events' },
] as const;

const staffViews = [
  { id: 'public', label: 'Public events' },
  { id: 'private', label: 'Private days' },
] as const;

type EventView = (typeof driverViews | typeof staffViews)[number]['id'];
type EventKind = 'public' | 'private';
const dayColors = {
  public: { background: palette.accentSoft, border: '#3A618B', ink: palette.accent, label: 'Public day' },
  private: { background: '#35274E', border: '#6A5288', ink: '#C4B5FD', label: 'Private day' },
};
const previousDayColors = { background: '#262d39', border: '#4b5565', ink: '#b8c3d2' };
const dateBadge = new Intl.DateTimeFormat('en-US', { day: 'numeric', month: 'short', timeZone: 'UTC' });
const weekday = new Intl.DateTimeFormat('en-US', { weekday: 'short', timeZone: 'UTC' });

export default function EventsScreen() {
  const { account } = useAuth();
  if (account?.type !== 'user' && account?.type !== 'employee') return null;

  return <EventBrowser
    key={`${account.type}-${account.id}`}
    driver={account.type === 'user'}
    office={account.type === 'employee' && account.role === 'office_staff'}
  />;
}

function EventBrowser({ driver, office }: { driver: boolean; office: boolean }) {
  const { api } = useAuth();
  const [view, setView] = useState<EventView>(driver ? 'mine' : 'public');
  const [events, setEvents] = useState<TrackEvent[] | null>(null);
  const [error, setError] = useState(false);
  const [refresh, setRefresh] = useState(0);

  useFocusEffect(useCallback(() => {
    const controller = new AbortController();
    setError(false);
    api<{ events: TrackEvent[] }>(driver ? '/driver/events?include_past=1' : '/staff/events', {
      signal: controller.signal,
    })
      .then(body => { if (!controller.signal.aborted) setEvents(body.events); })
      .catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [api, driver, refresh]));

  const views = driver ? driverViews : staffViews;
  const tabs = <View accessibilityRole="tablist" accessibilityLabel="Event views" style={styles.tabs}>
    {views.map(option => <Pressable
      key={option.id}
      accessibilityRole="tab"
      accessibilityState={{ selected: option.id === view }}
      onPress={() => setView(option.id)}
      style={({ pressed }) => [styles.tab, option.id === view && styles.tabSelected, pressed && styles.pressed]}
    >
      <Text style={[styles.tabText, option.id === view && styles.tabTextSelected]}>{option.label}</Text>
    </Pressable>)}
  </View>;

  return <Screen header={tabs} keyboardShouldPersistTaps="handled">
    {office ? <View style={styles.section}>
      {view === 'public' ? <View style={styles.eventActions}>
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

    {error ? <View style={styles.section}>
      <Empty title="Couldn’t load events" detail="Try again to refresh the schedule." />
      <Button title="Try again" tone="secondary" onPress={() => setRefresh(value => value + 1)} />
    </View> : !events ? (
      <ActivityIndicator color={palette.accent} accessibilityLabel="Loading events" />
    ) : view === 'mine' ? (
      <MyEvents events={events.filter(event => event.has_event_access)} onExplore={() => setView('explore')} />
    ) : view === 'explore' ? (
      <ExploreEvents events={events.filter(event => event.type === 'public' && !event.is_past)} />
    ) : (
      <StaffEvents events={events.filter(event => event.type === view && !event.is_past)} privateView={view === 'private'} />
    )}
  </Screen>;
}

function MyEvents({ events, onExplore }: { events: TrackEvent[]; onExplore: () => void }) {
  if (!events.length) return <>
    <Empty title="No confirmed events yet" detail="Your tickets, private bookings, and accepted invitations will appear here." />
    <Button title="Explore events" tone="secondary" onPress={onExplore} />
  </>;

  const upcoming: TrackEvent[] = [];
  const previous: TrackEvent[] = [];
  for (const event of events) {
    if (event.has_ended ?? event.is_past) previous.push(event);
    else upcoming.push(event);
  }
  return <>
    {upcoming.length ? <View style={styles.section}>
      <SectionTitle title="Upcoming" />
      <EventList events={upcoming} driver colored />
    </View> : null}
    {previous.length ? <View style={styles.section}>
      <SectionTitle title="Previous events" />
      <EventList events={previous.reverse()} driver colored previous />
    </View> : null}
  </>;
}

function StaffEvents({ events, privateView }: { events: TrackEvent[]; privateView: boolean }) {
  return events.length ? <EventList events={events} /> : <Empty
    title={privateView ? 'No private days scheduled' : 'No public events scheduled'}
    detail={privateView ? 'Booked private days will appear here.' : 'Upcoming public events will appear here.'}
  />;
}

function ExploreEvents({ events }: { events: TrackEvent[] }) {
  const [query, setQuery] = useState('');
  const [calendarOpen, setCalendarOpen] = useState(false);
  const [calendarMonth, setCalendarMonth] = useState<string>();
  const [selectedDay, setSelectedDay] = useState<string>();

  const words = query.toLowerCase().split(/[\s,]+/).filter(Boolean);
  const matching = events.filter(event => {
    const searchable = `${event.name} ${event.track.name} ${event.track.location}`.toLowerCase();
    return words.every(word => searchable.includes(word));
  });
  const visible = selectedDay ? matching.filter(event => event.date === selectedDay) : matching;
  const firstMonth = dateValue(new Date()).slice(0, 7);
  const lastMonth = events.at(-1)?.date.slice(0, 7) ?? firstMonth;
  const month = calendarMonth ?? firstMonth;
  const dayLabels = new Map<string, string>();
  if (calendarOpen) {
    const counts = new Map<string, number>();
    for (const event of matching) {
      if (event.date.startsWith(month)) counts.set(event.date, (counts.get(event.date) ?? 0) + 1);
    }
    for (const [date, count] of counts) dayLabels.set(date, `${count} ${count === 1 ? 'event' : 'events'}`);
  }

  function search(value: string) {
    setQuery(value);
    setSelectedDay(undefined);
  }

  return <>
    <View style={styles.section}>
      <View style={styles.search}>
        <SymbolView
          name={{ ios: 'magnifyingglass', android: 'search', web: 'search' }}
          size={19} tintColor={palette.muted} accessible={false}
        />
        <Field
          accessibilityLabel="Search events"
          placeholder="Search event, track, city, or state"
          value={query}
          onChangeText={search}
          autoCorrect={false}
          autoCapitalize="none"
          returnKeyType="search"
          style={styles.searchInput}
        />
        {query ? <Pressable accessibilityRole="button" accessibilityLabel="Clear search" onPress={() => search('')} style={styles.clear}>
          <SymbolView name={{ ios: 'xmark.circle.fill', android: 'cancel', web: 'cancel' }} size={17} tintColor={palette.muted} accessible={false} />
        </Pressable> : null}
      </View>
      <View style={styles.eventActions}>
        <Pressable
          accessibilityRole="button"
          accessibilityState={{ expanded: calendarOpen }}
          onPress={() => {
            setCalendarOpen(!calendarOpen);
            if (calendarOpen) setSelectedDay(undefined);
          }}
          style={({ pressed }) => [styles.exploreControl, pressed && styles.pressed]}
        >
          <SymbolView name={{ ios: 'calendar', android: 'calendar_month', web: 'calendar_month' }} size={17} tintColor={palette.accent} accessible={false} />
          <Text style={styles.toolLabel}>Event calendar</Text>
        </Pressable>
        <Pressable
          accessibilityRole="button"
          onPress={() => router.push('/private-rentals')}
          style={({ pressed }) => [styles.exploreControl, pressed && styles.pressed]}
        >
          <Text style={styles.toolLabel}>Browse private days</Text>
        </Pressable>
      </View>
      {calendarOpen ? <MonthCalendar
        month={month}
        firstMonth={firstMonth}
        lastMonth={lastMonth}
        dayLabels={dayLabels}
        selectedDay={selectedDay}
        onMonthChange={next => { setCalendarMonth(next); setSelectedDay(undefined); }}
        onDaySelect={date => setSelectedDay(selectedDay === date ? undefined : date)}
      /> : null}
    </View>
    {selectedDay ? <SectionTitle
      title={eventDate(selectedDay)}
      action={<Pressable accessibilityRole="button" onPress={() => setSelectedDay(undefined)} hitSlop={10}>
        <Text style={styles.toolLabel}>All dates</Text>
      </Pressable>}
    /> : null}
    {visible.length ? <EventList events={visible} driver /> : <Empty
      title={words.length ? 'No matching events' : 'No upcoming public events'}
      detail={words.length ? 'Try a different event, track, city, or state.' : 'Public events will appear here when tracks publish them.'}
    />}
  </>;
}

function EventList({ events, driver = false, colored = false, previous = false }: {
  events: TrackEvent[]; driver?: boolean; colored?: boolean; previous?: boolean;
}) {
  const rows = events.map((event, index) => <ScheduleRow
    key={event.id}
    event={event}
    driver={driver}
    kind={colored ? (event.type === 'private' ? 'private' : 'public') : undefined}
    previous={previous}
    divided={!colored && index > 0}
  />);
  return colored ? <View style={styles.section}>{rows}</View> : <Card style={styles.list}>{rows}</Card>;
}

function ScheduleRow({ event, driver, kind, divided, previous }: {
  event: TrackEvent;
  driver: boolean;
  kind?: EventKind;
  divided: boolean;
  previous: boolean;
}) {
  const day = new Date(`${event.date}T12:00:00Z`);
  const tint = previous ? previousDayColors : kind ? dayColors[kind] : undefined;
  const time = event.start_time ? `${timeLabel(event.start_time)}${event.end_time ? `–${timeLabel(event.end_time)}` : ''}` : undefined;
  const price = driver && !event.has_event_access ? `Driver ${money(event.prices.driver)}` : undefined;
  const status = previous ? 'Event ended' : driver ? event.ticket_status : undefined;

  return <Pressable
    accessibilityRole="button"
    onPress={() => router.push(`/event/${event.id}`)}
    style={({ pressed }) => [
      styles.row,
      divided && styles.divider,
      tint && [styles.coloredRow, { backgroundColor: tint.background, borderColor: tint.border, borderStartColor: tint.ink }],
      pressed && styles.pressed,
    ]}
  >
    <View style={[styles.date, tint && styles.coloredDate]}>
      <Text style={[styles.dateDay, tint && { color: tint.ink }]}>{dateBadge.format(day)}</Text>
      <Text style={styles.meta}>{weekday.format(day)}</Text>
    </View>
    <View style={styles.copy}>
      <Text style={styles.title}>{event.name}</Text>
      {kind && tint ? <View style={styles.rowFooter}>
        <Text style={[styles.kind, { color: tint.ink }]}>{dayColors[kind].label}</Text>
        <Text style={styles.meta}>{event.track.name}</Text>
      </View> : <Text style={styles.meta}>{[event.track.name, event.track.location].filter(Boolean).join(' · ')}</Text>}
      {time ? <Text style={styles.meta}>{time}</Text> : null}
      {price || status ? <View style={styles.rowFooter}>
        {price ? <Text style={styles.price}>{price}</Text> : null}
        {status ? <Text style={[styles.status, event.has_event_access && styles.booked, previous && styles.endedBadge]}>{status}</Text> : null}
      </View> : null}
    </View>
    <Text style={[styles.arrow, tint && { color: tint.ink }]} accessible={false}>›</Text>
  </Pressable>;
}

const styles = StyleSheet.create({
  tabs: { flexDirection: 'row', padding: 3, gap: 4, backgroundColor: palette.surface, borderColor: palette.line, borderWidth: 1, borderRadius: 14 },
  tab: { flex: 1, minHeight: 44, padding: 8, flexDirection: 'row', alignItems: 'center', justifyContent: 'center', borderRadius: 10 },
  tabSelected: { backgroundColor: palette.accentSoft },
  tabText: { flexShrink: 1, color: palette.muted, fontSize: 14, fontWeight: '800', textAlign: 'center' },
  tabTextSelected: { color: palette.accent },
  section: { gap: 8 },
  eventActions: { flexDirection: 'row', gap: 8 },
  eventAction: { flex: 1 },
  tool: { minHeight: 44, flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8, paddingHorizontal: 13, paddingVertical: 6, borderRadius: 8, backgroundColor: palette.accentSoft },
  toolLabel: { flexShrink: 1, color: palette.accent, fontSize: 14, fontWeight: '800' },
  search: { minHeight: 48, flexDirection: 'row', alignItems: 'center', paddingHorizontal: 12, borderWidth: 1, borderColor: palette.line, borderRadius: 10, backgroundColor: palette.surface },
  searchInput: { flex: 1, height: 'auto', minHeight: 46, paddingHorizontal: 10, paddingVertical: 9, borderWidth: 0, backgroundColor: 'transparent' },
  clear: { minWidth: 34, minHeight: 44, alignItems: 'center', justifyContent: 'center' },
  exploreControl: { flex: 1, minHeight: 44, flexDirection: 'row', justifyContent: 'center', alignItems: 'center', gap: 6, paddingHorizontal: 7, paddingVertical: 6, borderColor: palette.line, borderWidth: 1, borderRadius: 9, backgroundColor: palette.surface },
  list: { paddingVertical: 0, paddingHorizontal: 12 },
  row: { minHeight: 76, flexDirection: 'row', alignItems: 'center', gap: 11, paddingVertical: 10 },
  coloredRow: { paddingHorizontal: 11, borderRadius: 10, borderWidth: 1, borderStartWidth: 4 },
  divider: { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: palette.line },
  date: { minWidth: 55, paddingVertical: 7, paddingHorizontal: 5, borderRadius: 8, backgroundColor: palette.accentSoft, gap: 2, alignItems: 'center' },
  coloredDate: { backgroundColor: palette.canvas },
  dateDay: { color: palette.accent, fontSize: 13, fontWeight: '900' },
  copy: { flex: 1, gap: 3 },
  title: { color: palette.ink, fontSize: 16, fontWeight: '800' },
  meta: { color: palette.muted, fontSize: 12 },
  kind: { fontSize: 12, fontWeight: '800' },
  rowFooter: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', columnGap: 8, rowGap: 2, marginTop: 2 },
  price: { color: palette.ink, fontSize: 12, fontWeight: '800' },
  status: { color: palette.muted, fontSize: 12, fontWeight: '800' },
  booked: { color: palette.green, backgroundColor: palette.greenSoft, paddingHorizontal: 7, paddingVertical: 4, borderRadius: 7 },
  endedBadge: { color: palette.warning, backgroundColor: palette.warningSoft },
  arrow: { color: palette.accent, fontSize: 25 },
  pressed: { opacity: .65 },
});
