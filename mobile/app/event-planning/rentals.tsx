import { router, Stack, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { useCallback, useMemo, useState } from 'react';
import { Alert, Pressable, StyleSheet, Text, View } from 'react-native';

import { RentalPolicyEditor, type RentalPolicy } from '@/components/RentalPolicyEditor';
import { RentalScheduleWizard, type RentalSchedule, type ScheduleMode } from '@/components/RentalScheduleWizard';
import { Button, Card, Empty, Loading, Screen, ui } from '@/components/ui';
import { calendarDays, dateFromValue, dateValue, shiftMonth } from '@/lib/calendar';
import { eventDate, money } from '@/lib/format';
import { confirmRentalReopening } from '@/lib/rentalApproval';
import { palette } from '@/lib/theme';
import { useAuth } from '@/providers/AuthProvider';

type RentalSlot = {
  id: number; name: string; date: string; start_time: string; end_time: string; automatic?: boolean;
  price: number; driver_limit: number; status: 'open' | 'held' | 'booked';
  booking?: { id: number; name: string } | null;
};
type CalendarEvent = { id: number; name: string; date: string; type?: string; start_time?: string | null; end_time?: string | null };
type Rentals = {
  month: { value: string }; today: string; max_batch_days: number; slots: RentalSlot[]; events: CalendarEvent[];
  policy?: RentalPolicy;
};
type SkippedOpening = { date: string; start_time: string; end_time: string; message: string };
type ScheduleResult = Rentals & { result: { added: number; reopened?: number; first_date: string; skipped: SkippedOpening[] } | null };
const monthLabel = new Intl.DateTimeFormat('en-US', { month: 'long', year: 'numeric' });
const standardTerms = { start_time: '09:00', end_time: '17:00', price: '2500.00', driver_limit: 20 };

export default function RentalAvailabilityScreen() {
  const { view } = useLocalSearchParams<{ view?: string }>();
  const eventCalendar = view === 'events';
  const { account, api } = useAuth();
  const [month, setMonth] = useState(() => dateValue(new Date()).slice(0, 7));
  const [data, setData] = useState<Rentals | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [reload, setReload] = useState(0);
  const [selectedDate, setSelectedDate] = useState<string>();
  const [wizard, setWizard] = useState<ScheduleMode | null>(null);
  const [editing, setEditing] = useState(false);
  const [skipped, setSkipped] = useState<SkippedOpening[]>([]);
  const [showSkipped, setShowSkipped] = useState(false);

  useFocusEffect(useCallback(() => {
    if (account?.type !== 'employee' || account.role !== 'office_staff') return;
    let active = true;
    setLoading(true);
    api<Rentals>(`/staff/private-rentals?month=${month}`)
      .then(result => { if (active) setData(result); })
      .catch(caught => { if (active) setError(caught instanceof Error ? caught.message : 'Unable to load rental availability.'); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [account, api, month, reload]));

  const days = useMemo(() => calendarDays(month), [month]);
  const monthSlots = useMemo(() => groupByDate(data?.slots ?? []), [data?.slots]);
  const monthEvents = useMemo(() => groupByDate(data?.events ?? []), [data?.events]);
  const goBack = () => router.canGoBack() ? router.back() : router.replace('/events');

  if (account?.type !== 'employee' || account.role !== 'office_staff') return <Screen>
    <Action title="‹ Events" onPress={goBack} /><Empty title="Office staff only" detail="Rental availability is managed by office staff." />
  </Screen>;
  if (loading && !data) return <Loading />;
  if (!data) return <Screen>
    <Action title="‹ Events" onPress={goBack} /><Empty title="Rental calendar unavailable" detail={error || 'Try again in a moment.'} />
    <Button title="Try again" onPress={() => { setError(''); setReload(value => value + 1); }} />
  </Screen>;

  const selected = selectedDate ?? (month === data.today.slice(0, 7) ? data.today : `${month}-01`);
  const slots = monthSlots[selected] ?? [];
  const events = (monthEvents[selected] ?? []).filter(event => event.type !== 'private');
  const policy = data.policy;
  const rule = policy?.overrides[selected];
  const reserved = slots.some(slot => slot.status !== 'open');
  const canEdit = selected >= data.today && Boolean(policy?.enabled) && !reserved && !events.length;

  function selectDay(date: string) {
    setEditing(false);
    setError('');
    setSelectedDate(date);
    setMonth(date.slice(0, 7));
  }

  function browseMonth(next: string) {
    setSelectedDate(undefined);
    setEditing(false);
    setError('');
    setMonth(next);
  }

  async function saveSchedule(schedule: RentalSchedule, approvedClosedDates: string[] = []) {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const response = await api<ScheduleResult>(`/staff/private-rentals/schedule?month=${month}`, {
        method: 'POST', body: JSON.stringify({ ...schedule, approved_closed_dates: approvedClosedDates }),
      });
      setData(response);
      setMonth(response.month.value);
      if (response.result) setSelectedDate(response.result.first_date);
      const added = response.result?.added ?? 0;
      const reopened = response.result?.reopened ?? 0;
      const reopening = reopened ? ` Reopened ${reopened} ${reopened === 1 ? 'date' : 'dates'}.` : '';
      setNotice(response.result ? `Added ${added} ${added === 1 ? 'opening' : 'openings'}.${reopening}` : 'Automatic availability updated.');
      setSkipped(response.result?.skipped ?? []);
      setShowSkipped(false);
      setWizard(null);
    } catch (caught) {
      if (!confirmRentalReopening(caught, dates => saveSchedule(schedule, dates))) {
        setError(caught instanceof Error ? caught.message : 'Unable to save availability.');
      }
    } finally {
      setBusy(false);
    }
  }

  async function saveRule(values: Record<string, unknown>) {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const response = await api<Rentals>('/staff/private-rentals/override', { method: 'PUT', body: JSON.stringify({ date: selected, ...values }) });
      setData(response);
      setEditing(false);
      setNotice('Availability updated.');
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Unable to save availability.');
    } finally {
      setBusy(false);
    }
  }

  async function disableAutomatic() {
    if (!policy || busy) return;
    setBusy(true);
    setError('');
    try {
      const response = await api<Rentals>(`/staff/private-rentals/automatic?month=${month}`, {
        method: 'PUT', body: JSON.stringify({ ...policy, enabled: false }),
      });
      setData(response);
      setNotice('Automatic availability turned off.');
      setWizard(null);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Unable to turn off automatic availability.');
    } finally {
      setBusy(false);
    }
  }

  function remove(slot: RentalSlot) {
    Alert.alert('Remove this opening?', timeRange(slot.start_time, slot.end_time), [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Remove', style: 'destructive', onPress: async () => {
        setBusy(true);
        setError('');
        try {
          const response = await api<Rentals>(`/staff/private-rentals/${slot.id}`, { method: 'DELETE' });
          setData(response);
          setNotice('Opening removed.');
        } catch (caught) {
          setError(caught instanceof Error ? caught.message : 'Unable to remove the opening.');
        } finally {
          setBusy(false);
        }
      } },
    ]);
  }

  function openWizard(mode: ScheduleMode) {
    setError('');
    setWizard(mode);
  }

  if (wizard) return <RentalScheduleWizard day={selected} today={data.today} initialMode={wizard} defaults={policy?.sessions ?? [policy ?? standardTerms]}
    bookingDays={policy?.booking_days ?? 90} limit={data.max_batch_days ?? 366} busy={busy} error={error} onSave={saveSchedule}
    onClose={() => { setWizard(null); setError(''); }}
    onDisable={policy?.enabled ? () => Alert.alert('Turn off automatic availability?', 'Existing bookings will stay on the calendar.', [
      { text: 'Cancel', style: 'cancel' }, { text: 'Turn off', onPress: disableAutomatic },
    ]) : undefined} />;

  return <Screen>
    {eventCalendar ? <Stack.Screen options={{ title: 'Event calendar' }} /> : null}
    <Action title="‹ Events" onPress={goBack} />
    <Text accessibilityRole="header" style={styles.heading}>{eventCalendar ? 'Event calendar' : 'Private day availability'}</Text>
    {!eventCalendar ? <>
      <Button title="Set availability" onPress={() => openWizard('dates')} disabled={busy} />
      <Action title="Automatic scheduling" onPress={() => openWizard('rolling')} disabled={busy} />
    </> : null}
    {notice ? <Text style={styles.notice} accessibilityLiveRegion="polite">{notice}</Text> : null}
    {error ? <Text style={styles.error} accessibilityRole="alert">{error}</Text> : null}
    {skipped.length ? <Card style={styles.dayCard}>
      <Action title={`${showSkipped ? 'Hide' : 'Show'} ${skipped.length} skipped ${skipped.length === 1 ? 'opening' : 'openings'}`}
        onPress={() => setShowSkipped(value => !value)} />
      {showSkipped ? skipped.slice(0, 20).map(item => <Text key={`${item.date}-${item.start_time}`} style={ui.body}>
        {eventDate(item.date)} · {timeRange(item.start_time, item.end_time)} · {item.message}
      </Text>) : null}
      {showSkipped && skipped.length > 20 ? <Text style={ui.body}>Showing the first 20 skipped openings.</Text> : null}
    </Card> : null}

    <Card style={styles.calendarCard}>
      <View style={styles.calendarHead}>
        <Text accessibilityRole="header" style={styles.monthTitle}>{monthLabel.format(dateFromValue(`${month}-01`))}</Text>
        <View style={styles.monthNav}>
          <Action title="‹" label="Previous month" disabled={busy} onPress={() => browseMonth(shiftMonth(month, -1))} />
          <Action title="Today" disabled={busy} onPress={() => selectDay(data.today)} />
          <Action title="›" label="Next month" disabled={busy} onPress={() => browseMonth(shiftMonth(month, 1))} />
        </View>
      </View>
      <View style={styles.grid}>{['S', 'M', 'T', 'W', 'T', 'F', 'S'].map((day, index) => <Text key={index} style={styles.weekday}>{day}</Text>)}</View>
      <View style={styles.grid}>{days.map(day => {
        const daySlots = monthSlots[day.value] ?? [];
        const booking = daySlots.find(slot => slot.status === 'booked') ?? daySlots.find(slot => slot.status === 'held');
        const blocked = policy?.overrides[day.value]?.blocked;
        const hasEvent = monthEvents[day.value]?.some(event => event.type !== 'private');
        const open = daySlots.some(slot => slot.status === 'open');
        const state = booking?.status ?? (blocked ? 'blocked' : hasEvent ? 'event' : open ? 'open' : '');
        const active = selected === day.value;
        return <Pressable key={day.value} accessibilityRole="button" accessibilityState={{ selected: active, disabled: busy }}
          accessibilityLabel={`${eventDate(day.value)}${state ? `, ${state}` : ''}${open && booking ? ', openings remain' : ''}`}
          style={[styles.day, !day.inMonth && styles.outside, active && styles.selected]} onPress={() => selectDay(day.value)} disabled={busy}>
          <Text style={styles.dayNumber}>{day.day}</Text>
          <View style={styles.dots}>
            {state ? <View style={[styles.dot, { backgroundColor: statusColor(state) }]} /> : null}
            {open && booking ? <View style={[styles.dot, { backgroundColor: palette.green }]} /> : null}
          </View>
        </Pressable>;
      })}</View>
    </Card>

    <Card style={styles.dayCard}>
      <Text accessibilityRole="header" style={ui.title}>{eventDate(selected)}</Text>
      {selectedDate && selected >= data.today ? <Action title="Create public event" disabled={busy} onPress={() => router.push({
        pathname: '/event-planning/new', params: { date: selected },
      })} /> : null}
      {loading ? <Text style={ui.body}>Loading…</Text> : null}
      {events.map(event => <Text key={event.id} style={ui.body}>{event.name} · Public event</Text>)}
      {rule?.blocked ? <Text style={ui.body}>Closed to private rentals.</Text> : null}
      {!loading && !events.length && !rule?.blocked && !slots.length ? <Text style={ui.body}>No openings on this date.</Text> : null}
      {slots.map(slot => <View key={slot.id} style={styles.session}>
        <View style={styles.copy}>
          <Text style={styles.sessionTime}>{timeRange(slot.start_time, slot.end_time)}</Text>
          <Text style={ui.body}>{slot.booking ? `${slot.status === 'booked' ? 'Booked' : 'In checkout'} · ${slot.booking.name}` : `Open · ${money(slot.price)} · ${slot.driver_limit} drivers`}</Text>
        </View>
        {slot.status === 'booked' && slot.booking ? <Action title="Manage" onPress={() => router.push({
          pathname: '/event-planning/rental-booking/[id]', params: { id: String(slot.booking?.id) },
        })} /> : null}
        {slot.status === 'open' && !slot.automatic && selected >= data.today ? <Action title="Remove" onPress={() => remove(slot)} disabled={busy} /> : null}
      </View>)}
      {selected >= data.today && rule?.blocked ? <View style={styles.actions}>
        <Action title="Add sessions" onPress={() => openWizard('dates')} disabled={busy} />
        <Action title="Reopen date" onPress={() => saveRule({ action: 'reopen' })} disabled={busy} />
      </View> : null}
      {!editing && !rule?.blocked && selected >= data.today && !events.length ? <View style={styles.actions}>
        <Action title="Add sessions" onPress={() => openWizard('dates')} disabled={busy} />
        {canEdit && (rule || slots.some(slot => slot.automatic)) ? <Action title="Change hours" onPress={() => setEditing(true)} disabled={busy} /> : null}
        {canEdit && rule ? <Action title="Use default hours" onPress={() => saveRule({ action: 'reset' })} disabled={busy} /> : null}
        {canEdit ? <Action title="Block date" onPress={() => saveRule({ action: 'block' })} disabled={busy} /> : null}
      </View> : null}
    </Card>
    {editing && policy ? <RentalPolicyEditor key={selected} day={selected} policy={policy} busy={busy} onSave={saveRule} onClose={() => setEditing(false)} /> : null}
  </Screen>;
}

function Action({ title, label, onPress, disabled }: { title: string; label?: string; onPress: () => void; disabled?: boolean }) {
  return <Pressable accessibilityRole="button" accessibilityLabel={label} disabled={disabled} onPress={onPress} style={styles.action}>
    <Text style={[styles.actionText, disabled && styles.disabled]}>{title}</Text>
  </Pressable>;
}

function statusColor(status: string) {
  if (status === 'open') return palette.green;
  if (status === 'held') return palette.warning;
  if (status === 'booked') return palette.accent;
  return palette.muted;
}

function groupByDate<T extends { date: string }>(items: T[]) {
  return items.reduce<Record<string, T[]>>((result, item) => {
    (result[item.date] ||= []).push(item);
    return result;
  }, {});
}

function timeRange(start: string, end: string) {
  const format = (value: string) => {
    const [hour, minute] = value.split(':');
    return `${Number(hour) % 12 || 12}:${minute} ${Number(hour) < 12 ? 'AM' : 'PM'}`;
  };
  return `${format(start)}–${format(end)}`;
}

const styles = StyleSheet.create({
  heading: { color: palette.ink, fontSize: 25, fontWeight: '900' },
  notice: { color: palette.green, fontWeight: '800' }, error: { color: palette.red, fontWeight: '800' },
  calendarCard: { gap: 8, padding: 12 },
  calendarHead: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', gap: 4 },
  monthTitle: { color: palette.ink, fontSize: 18, fontWeight: '900' },
  monthNav: { flexDirection: 'row', alignItems: 'center', gap: 2 },
  grid: { flexDirection: 'row', flexWrap: 'wrap' },
  weekday: { width: '14.285%', textAlign: 'center', color: palette.muted, fontSize: 12, fontWeight: '800' },
  day: { width: '14.285%', minHeight: 44, borderWidth: 1, borderColor: 'transparent', borderRadius: 7, alignItems: 'center', justifyContent: 'center', gap: 4 },
  selected: { backgroundColor: palette.accentSoft, borderColor: palette.accent },
  outside: { opacity: .56 },
  dayNumber: { color: palette.ink, fontSize: 13, fontWeight: '800' },
  dots: { height: 5, flexDirection: 'row', gap: 3 },
  dot: { width: 5, height: 5, borderRadius: 3 },
  dayCard: { gap: 6 },
  session: { flexDirection: 'row', alignItems: 'center', gap: 8, borderTopWidth: 1, borderTopColor: palette.line, paddingVertical: 9 },
  copy: { flex: 1, minWidth: 0, gap: 2 },
  sessionTime: { color: palette.ink, fontWeight: '800' },
  actions: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', columnGap: 6 },
  action: { alignSelf: 'flex-start', minHeight: 40, paddingHorizontal: 6, justifyContent: 'center' },
  actionText: { color: palette.accent, fontWeight: '800' },
  disabled: { opacity: .6 },
});
