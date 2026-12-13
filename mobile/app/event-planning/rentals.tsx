import { router, useFocusEffect } from 'expo-router';
import { useCallback, useMemo, useState } from 'react';
import { Alert, Pressable, StyleSheet, Text, View } from 'react-native';

import { NativeDateTimeField } from '@/components/planning';
import { RentalPolicyEditor, type RentalPolicy } from '@/components/RentalPolicyEditor';
import { Button, Card, Empty, Field, Hero, Loading, Screen, SectionTitle, ui } from '@/components/ui';
import { calendarDateRange, calendarDays, dateFromValue, dateValue, shiftMonth } from '@/lib/calendar';
import { eventDate, money } from '@/lib/format';
import { palette } from '@/lib/theme';
import { useAuth } from '@/providers/AuthProvider';

type RentalSlot = {
  id: number; name: string; date: string; start_time: string; end_time: string;
  price: number; driver_limit: number; status: 'open' | 'held' | 'booked';
  booking?: { id: number; name: string; event_id?: number | null } | null;
};
type CalendarEvent = { id: number; name: string; date: string; start_time?: string | null; end_time?: string | null };
type Rentals = {
  month: { value: string; label: string; previous: string; next: string };
  today: string; max_batch_days: number; slots: RentalSlot[]; upcoming: RentalSlot[]; events: CalendarEvent[];
  policy?: RentalPolicy;
};
type SkippedDate = { date: string; message: string };
type BatchResult = Rentals & { created_dates: string[]; skipped: SkippedDate[] };
const monthLabel = new Intl.DateTimeFormat('en-US', { month: 'long', year: 'numeric' });

export default function RentalAvailabilityScreen() {
  const { account, api } = useAuth();
  const [month, setMonth] = useState(currentMonth());
  const [data, setData] = useState<Rentals | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [reload, setReload] = useState(0);
  const [selectedDate, setSelectedDate] = useState<string>();
  const [multiple, setMultiple] = useState(false);
  const [batchDates, setBatchDates] = useState<string[]>([]);
  const [range, setRange] = useState<{ start?: string } | null>(null);
  const [skippedDates, setSkippedDates] = useState<SkippedDate[]>([]);
  const [showSkipped, setShowSkipped] = useState(false);
  const [name, setName] = useState('Private track rental');
  const [startTime, setStartTime] = useState(timeFromValue('09:00'));
  const [endTime, setEndTime] = useState(timeFromValue('17:00'));
  const [price, setPrice] = useState('2500.00');
  const [driverLimit, setDriverLimit] = useState('20');
  const [policyEditor, setPolicyEditor] = useState<'automatic' | 'override' | null>(null);

  useFocusEffect(useCallback(() => {
    if (account?.type !== 'employee' || account.role !== 'office_staff') return;
    let active = true;
    setLoading(true);
    api<Rentals>(`/staff/private-rentals?month=${month}`)
      .then(result => {
        if (!active) return;
        setData(result);
        setError('');
      })
      .catch(caught => { if (active) setError(caught instanceof Error ? caught.message : 'Unable to load rental availability.'); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [account, api, month, reload]));

  const days = useMemo(() => calendarDays(month), [month]);
  const monthSlots = useMemo(() => groupByDate(data?.slots || []), [data?.slots]);
  const monthEvents = useMemo(() => groupByDate(data?.events || []), [data?.events]);
  const selectedValue = selectedDate ?? data?.today ?? todayValue();
  const selectedSlots = monthSlots[selectedValue] || [];
  const selectedEvents = monthEvents[selectedValue] || [];
  const goBack = () => router.canGoBack() ? router.back() : router.replace('/events');

  if (account?.type !== 'employee' || account.role !== 'office_staff') return <Screen><BackButton onPress={goBack} /><Empty title="Office staff only" detail="Rental availability is managed by back-office track staff." /></Screen>;
  if (loading && !data) return <Loading />;
  if (!data) return <Screen><BackButton onPress={goBack} /><Empty title="Rental calendar unavailable" detail={error || 'Try again in a moment.'} /><Button title="Try again" onPress={() => setReload(value => value + 1)} /></Screen>;

  const dates = multiple ? batchDates : [selectedValue];
  const batchLimit = data.max_batch_days ?? 366;

  const selectDay = (value: string) => {
    if (value < data.today) return;
    setNotice(''); setError('');
    if (!multiple) {
      setSelectedDate(value);
      setMonth(value.slice(0, 7));
      return;
    }
    if (range && !range.start) {
      setRange({ start: value });
      return;
    }
    const additional = range?.start ? calendarDateRange(range.start, value, batchLimit) : [value];
    const next = !range && batchDates.includes(value)
      ? batchDates.filter(day => day !== value)
      : additional && [...new Set([...batchDates, ...additional])].sort();
    if (!next || next.length > batchLimit) {
      setError(`Select up to ${batchLimit} dates at a time.`);
      return;
    }
    setBatchDates(next);
    setRange(null);
  };

  function changeMode(next: boolean) {
    setMultiple(next);
    setRange(null);
    setNotice('');
    setError('');
  }

  function clearSelection() {
    setBatchDates([]);
    setRange(null);
    setSkippedDates([]);
    setShowSkipped(false);
    setNotice('');
    setError('');
  }

  const create = async () => {
    if (!dates.length || range || busy || loading) return;
    setBusy(true); setError(''); setNotice('');
    const settings = { name, start_time: timeValue(startTime), end_time: timeValue(endTime), price, driver_limit: driverLimit };
    try {
      if (!multiple) {
        const result = await api<Rentals>('/staff/private-rentals', { method: 'POST', body: JSON.stringify({ ...settings, date: selectedValue }) });
        setData(result); setMonth(result.month.value); setNotice('Rental availability published.');
      } else {
        const result = await api<BatchResult>(`/staff/private-rentals?month=${month}`, { method: 'POST', body: JSON.stringify({ ...settings, dates }) });
        setData(result);
        setBatchDates(result.skipped.map(day => day.date));
        setSkippedDates(result.skipped);
        setShowSkipped(false);
        const published = result.created_dates.length;
        const skipped = result.skipped.length;
        setNotice(published ? `Published ${dateCount(published)}.${skipped ? ` ${dateCount(skipped)} skipped.` : ''}` : `All ${dateCount(skipped)} skipped.`);
      }
    } catch (caught) { setError(caught instanceof Error ? caught.message : 'Unable to add rental availability.'); }
    finally { setBusy(false); }
  };
  const remove = (slot: RentalSlot) => Alert.alert('Remove rental availability?', `${slot.name} · ${eventDate(slot.date)} at ${clockLabel(slot.start_time)}`, [{ text: 'Keep slot', style: 'cancel' }, { text: 'Remove', style: 'destructive', onPress: async () => {
    setBusy(true); setError(''); setNotice('');
    try {
      await api<Rentals>(`/staff/private-rentals/${slot.id}`, { method: 'DELETE' });
      setReload(value => value + 1);
      setNotice('Rental availability removed.');
    }
    catch (caught) { setError(caught instanceof Error ? caught.message : 'Unable to remove rental availability.'); }
    finally { setBusy(false); }
  } }]);

  const savePolicy = async (values: Record<string, unknown>) => {
    if (!policyEditor || busy) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const result = await api<Rentals>(`/staff/private-rentals/${policyEditor}?month=${month}`, {
        method: 'PUT', body: JSON.stringify(values),
      });
      setData(result);
      setMonth(result.month.value);
      if (policyEditor === 'override' && typeof values.date === 'string') setSelectedDate(values.date);
      setPolicyEditor(null);
      setNotice('Private day availability updated.');
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Unable to save availability.');
    } finally {
      setBusy(false);
    }
  };

  return <Screen>
    <BackButton onPress={goBack} />
    <Hero eyebrow="Office staff" title="Private day availability" subtitle="Choose dates and publish private track rental hours." />
    {notice && !multiple ? <Notice tone="success" text={notice} /> : null}
    {error ? <Notice tone="error" text={error} /> : null}
    {data.policy && !policyEditor ? <Button
      title={data.policy.enabled ? 'Automatic availability settings' : 'Set up automatic availability'}
      tone="secondary" onPress={() => setPolicyEditor('automatic')}
    /> : null}
    {data.policy && policyEditor === 'automatic' ? <RentalPolicyEditor
      mode={policyEditor} today={data.today} day={selectedValue}
      policy={data.policy} busy={busy} onSave={savePolicy} onClose={() => setPolicyEditor(null)}
    /> : null}

    <Card style={styles.calendarCard}>
      <View style={styles.calendarHead}>
        <Text accessibilityRole="header" style={styles.monthTitle}>{monthLabel.format(dateFromValue(`${month}-01`))}</Text>
        <View style={styles.monthNav}>
          <Pressable accessibilityRole="button" accessibilityLabel="Previous month" disabled={busy} onPress={() => setMonth(value => shiftMonth(value, -1))} style={styles.navButton}><Text style={styles.navText}>‹</Text></Pressable>
          <Pressable accessibilityRole="button" disabled={busy} onPress={() => multiple ? setMonth(data.today.slice(0, 7)) : selectDay(data.today)} style={styles.todayButton}><Text style={styles.todayText}>Today</Text></Pressable>
          <Pressable accessibilityRole="button" accessibilityLabel="Next month" disabled={busy} onPress={() => setMonth(value => shiftMonth(value, 1))} style={styles.navButton}><Text style={styles.navText}>›</Text></Pressable>
        </View>
      </View>
      <View accessibilityRole="tablist" style={styles.modeRow}>
        <SelectionTab label="One day" selected={!multiple} disabled={busy} onPress={() => changeMode(false)} />
        <SelectionTab label="Multiple days" selected={multiple && !range} disabled={busy} onPress={() => changeMode(true)} />
        <SelectionTab label="Date range" selected={Boolean(range)} disabled={busy} onPress={() => {
          changeMode(true);
          setRange({});
        }} />
      </View>
      {multiple ? <>
        <View style={styles.selectionBar}>
          <Text style={styles.itemTitle} accessibilityLiveRegion="polite">{dateCount(batchDates.length)} selected</Text>
          {range ? <Pressable accessibilityRole="button" disabled={busy} onPress={() => setRange(null)} style={styles.selectionAction}>
            <Text style={styles.todayText}>Cancel range</Text>
          </Pressable> : null}
          {batchDates.length ? <Pressable accessibilityRole="button" accessibilityLabel="Clear selected dates" disabled={busy} onPress={clearSelection} style={styles.selectionAction}>
            <Text style={styles.clearText}>Clear</Text>
          </Pressable> : null}
        </View>
        {range ? <Text style={styles.help} accessibilityLiveRegion="polite">{range.start ? `Tap the last day of the range starting ${eventDate(range.start)}.` : 'Tap the first day of the range.'}</Text> : null}
      </> : null}
      <View style={styles.legend}><Legend color="#12B76A" label="Open" /><Legend color="#F79009" label="Held" /><Legend color="#7F56D9" label="Booked" /><Legend color={palette.accent} label="Event" /></View>
      <View style={styles.weekRow}>{['S', 'M', 'T', 'W', 'T', 'F', 'S'].map((day, index) => <Text key={`${day}-${index}`} style={styles.weekday}>{day}</Text>)}</View>
      <View style={styles.calendarGrid}>{days.map(day => {
        const slots = monthSlots[day.value] || [];
        const events = monthEvents[day.value] || [];
        const past = day.value < data.today;
        const selected = !past && dates.includes(day.value);
        const rangeStart = range?.start === day.value;
        const disabled = past || busy;
        return <Pressable
          key={day.value}
          accessibilityRole="button"
          accessibilityLabel={rangeStart ? `${eventDate(day.value)}, range start` : data.policy?.overrides[day.value]?.blocked ? `${eventDate(day.value)}, blocked` : eventDate(day.value)}
          accessibilityState={{ selected, disabled }}
          disabled={disabled}
          onPress={() => selectDay(day.value)}
          style={[styles.dayCell, !day.inMonth && !selected && !rangeStart && styles.outsideDay, past && styles.pastDay]}
        >
          <View style={[styles.dayBadge, selected && styles.selectedDay, rangeStart && styles.rangeStart]}>
            <Text style={[styles.dayNumber, selected && !rangeStart && styles.selectedDayText]}>{day.day}</Text>
          </View>
          <View style={styles.daySignals}>{slots.slice(0, 3).map(slot => <View key={slot.id} style={[styles.signal, { backgroundColor: statusColor(slot.status) }]} />)}{events.length ? <View style={[styles.signal, { backgroundColor: palette.accent }]} /> : null}{data.policy?.overrides[day.value]?.blocked ? <View style={[styles.signal, { backgroundColor: palette.red }]} /> : null}</View>
        </Pressable>;
      })}</View>
    </Card>

    {!multiple ? <Card style={styles.selectedCard}>
      <View style={ui.between}><View><Text style={styles.kicker}>SELECTED DATE</Text><Text style={styles.selectedTitle}>{eventDate(selectedValue)}</Text></View><Text style={styles.selectedCount}>{selectedSlots.length + selectedEvents.length}</Text></View>
      {selectedEvents.map(event => <View key={`event-${event.id}`} style={styles.dateItem}><View style={[styles.dateMark, { backgroundColor: palette.navy }]} /><View style={{ flex: 1 }}><Text style={styles.itemTitle}>{event.name}</Text><Text style={ui.body}>{timeRange(event.start_time, event.end_time)} · Existing event</Text></View></View>)}
      {selectedSlots.map(slot => <View key={`slot-${slot.id}`} style={styles.dateItem}><View style={[styles.dateMark, { backgroundColor: statusColor(slot.status) }]} /><View style={{ flex: 1 }}><Text style={styles.itemTitle}>{slot.name}</Text><Text style={ui.body}>{clockLabel(slot.start_time)}–{clockLabel(slot.end_time)} · {money(slot.price)}</Text></View>{slot.status === 'booked' && slot.booking ? <ManageBooking id={slot.booking.id} name={slot.name} /> : <Status value={slot.status} />}</View>)}
      {!selectedEvents.length && !selectedSlots.length ? <Text style={styles.help}>No scheduled events or rental windows on this date.</Text> : null}
      {data.policy?.enabled && policyEditor !== 'override' ? <Button title="Change or block this date" tone="secondary" onPress={() => setPolicyEditor('override')} disabled={busy} /> : null}
    </Card> : null}
    {data.policy && !multiple && policyEditor === 'override' ? <RentalPolicyEditor
      key={selectedValue} mode="override" today={data.today} day={selectedValue}
      policy={data.policy} busy={busy} onSave={savePolicy} onClose={() => setPolicyEditor(null)}
    /> : null}

    <SectionTitle title="Add availability" />
    <Card style={styles.formCard}>
      {multiple ? <Text style={styles.help}>These hours, price, and driver limit apply to each selected date. Overlapping dates are skipped.</Text> : null}
      <LabeledField label="Slot name" value={name} onChangeText={setName} maxLength={120} />
      {!multiple ? <NativeDateTimeField label="Available date" value={dateFromValue(selectedValue)} mode="date" minimumDate={dateFromValue(data.today)} onChange={value => value && !busy && selectDay(dateValue(value))} /> : null}
      <View style={styles.twoColumn}><View style={styles.column}><NativeDateTimeField label="Start time" value={startTime} mode="time" onChange={value => value && setStartTime(value)} /></View><View style={styles.column}><NativeDateTimeField label="End time" value={endTime} mode="time" onChange={value => value && setEndTime(value)} /></View></View>
      <View style={styles.twoColumn}><View style={styles.column}><LabeledField label="Price (USD)" value={price} onChangeText={setPrice} keyboardType="decimal-pad" /></View><View style={styles.column}><LabeledField label="Driver limit" value={driverLimit} onChangeText={setDriverLimit} keyboardType="number-pad" /></View></View>
      <Button title={busy ? 'Publishing…' : multiple && dates.length ? `Publish ${dateCount(dates.length)}` : 'Publish rental availability'} onPress={create} disabled={busy || loading || !dates.length || Boolean(range)} />
      {notice && multiple ? <Notice tone="success" text={notice} /> : null}
      {multiple && skippedDates.length ? <View style={styles.skippedDates}>
        <Pressable accessibilityRole="button" accessibilityState={{ expanded: showSkipped }} onPress={() => setShowSkipped(value => !value)} style={styles.selectionAction}>
          <Text style={styles.todayText}>{showSkipped ? 'Hide' : 'Show'} {dateCount(skippedDates.length)} skipped</Text>
        </Pressable>
        {showSkipped ? skippedDates.map(day => <View key={day.date} style={styles.dateItem}>
          <View style={styles.column}><Text style={styles.itemTitle}>{eventDate(day.date)}</Text><Text style={styles.help}>{day.message}</Text></View>
        </View>) : null}
      </View> : null}
    </Card>

    <SectionTitle title="Upcoming rental slots" />
    {data.upcoming.length ? data.upcoming.map(slot => <Card key={slot.id} style={styles.slotCard}>
      <View style={styles.slotDate}><Text style={styles.slotMonth}>{dateFromValue(slot.date).toLocaleString('en-US', { month: 'short' }).toUpperCase()}</Text><Text style={styles.slotDay}>{dateFromValue(slot.date).getDate()}</Text></View>
      <View style={styles.slotCopy}><View style={styles.slotHeading}><Text style={styles.slotName}>{slot.name}</Text><Status value={slot.status} /></View><Text style={ui.body}>{clockLabel(slot.start_time)}–{clockLabel(slot.end_time)} · {money(slot.price)} · {slot.driver_limit} drivers</Text><Text style={styles.bookingText}>{slot.booking ? `${slot.booking.name} · ${slot.status === 'booked' ? 'Confirmed renter' : 'Payment hold'}` : 'Visible to drivers'}</Text></View>
      {slot.status === 'open' ? <Pressable disabled={busy} onPress={() => remove(slot)} style={styles.removeButton}><Text style={styles.removeText}>Remove</Text></Pressable> : null}
      {slot.status === 'booked' && slot.booking ? <ManageBooking id={slot.booking.id} name={slot.name} /> : null}
    </Card>) : <Empty title="No rental availability yet" detail="Choose a date and publish the first private-rental window." />}
  </Screen>;
}

function ManageBooking({ id, name }: { id: number; name: string }) {
  return <Pressable accessibilityRole="button" accessibilityLabel={`Manage ${name}`} style={styles.removeButton}
    onPress={() => router.push({ pathname: '/event-planning/rental-booking/[id]', params: { id: String(id) } })}>
    <Text style={styles.todayText}>Manage</Text>
  </Pressable>;
}

function LabeledField({ label, ...props }: { label: string } & React.ComponentProps<typeof Field>) { return <View><Text style={ui.label}>{label}</Text><Field {...props} /></View>; }
function SelectionTab({ label, selected, disabled, onPress }: { label: string; selected: boolean; disabled: boolean; onPress: () => void }) {
  return <Pressable accessibilityRole="tab" accessibilityState={{ selected, disabled }} disabled={disabled || selected} onPress={onPress} style={[styles.modeTab, selected && styles.modeSelected]}>
    <Text style={selected ? styles.todayText : styles.clearText}>{label}</Text>
  </Pressable>;
}
function dateCount(count: number) { return `${count} ${count === 1 ? 'date' : 'dates'}`; }
function BackButton({ onPress }: { onPress: () => void }) { return <Pressable accessibilityRole="button" accessibilityLabel="Back to events" hitSlop={8} onPress={onPress} style={({ pressed }) => [styles.backButton, pressed && styles.backButtonPressed]}><Text style={styles.backArrow}>‹</Text><Text style={styles.backText}>Events</Text></Pressable>; }
function Legend({ color, label }: { color: string; label: string }) { return <View style={styles.legendItem}><View style={[styles.legendDot, { backgroundColor: color }]} /><Text style={styles.legendText}>{label}</Text></View>; }
function Status({ value }: { value: RentalSlot['status'] }) { return <View style={[styles.status, { backgroundColor: statusSoft(value) }]}><Text style={[styles.statusText, { color: statusColor(value) }]}>{value === 'open' ? 'Open' : value === 'held' ? 'Held' : 'Booked'}</Text></View>; }
function Notice({ tone, text }: { tone: 'success' | 'error'; text: string }) { return <View style={[styles.notice, tone === 'success' ? styles.successNotice : styles.errorNotice]}><Text style={[styles.noticeText, { color: tone === 'success' ? palette.green : palette.red }]}>{text}</Text></View>; }
function statusColor(value: RentalSlot['status']) { return value === 'open' ? '#12B76A' : value === 'held' ? '#F79009' : '#7F56D9'; }
function statusSoft(value: RentalSlot['status']) { return value === 'open' ? palette.greenSoft : value === 'held' ? palette.warningSoft : '#2D2547'; }
function groupByDate<T extends { date: string }>(items: T[]) { return items.reduce<Record<string, T[]>>((result, item) => { (result[item.date] ||= []).push(item); return result; }, {}); }
function currentMonth() { const value = new Date(); return `${value.getFullYear()}-${String(value.getMonth() + 1).padStart(2, '0')}`; }
function todayValue() { return dateValue(new Date()); }
function timeFromValue(value: string) { const [hours, minutes] = value.split(':').map(Number); const result = new Date(); result.setHours(hours, minutes, 0, 0); return result; }
function timeValue(value: Date) { return `${String(value.getHours()).padStart(2, '0')}:${String(value.getMinutes()).padStart(2, '0')}`; }
function clockLabel(value?: string | null) { if (!value) return 'All day'; const [hourValue, minute = '00'] = value.slice(0, 5).split(':'); const hour = Number(hourValue); return `${hour % 12 || 12}:${minute} ${hour < 12 ? 'AM' : 'PM'}`; }
function timeRange(start?: string | null, end?: string | null) { return start && end ? `${clockLabel(start)}–${clockLabel(end)}` : 'All day'; }

const styles = StyleSheet.create({
  backButton: { alignSelf: 'flex-start', minHeight: 40, flexDirection: 'row', alignItems: 'center', gap: 5, borderRadius: 12, borderWidth: 1, borderColor: palette.line, backgroundColor: palette.surface, paddingHorizontal: 13 }, backButtonPressed: { opacity: .65 }, backArrow: { color: palette.accent, fontSize: 28, lineHeight: 30, marginTop: -2 }, backText: { color: palette.ink, fontSize: 14, fontWeight: '900' },
  notice: { borderRadius: 14, padding: 14 }, successNotice: { backgroundColor: palette.greenSoft }, errorNotice: { backgroundColor: palette.redSoft }, noticeText: { fontWeight: '800' },
  calendarCard: { gap: 13, padding: 14 }, calendarHead: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', gap: 10 }, kicker: { color: palette.accent, fontSize: 10, fontWeight: '900', letterSpacing: 1 }, monthTitle: { color: palette.ink, fontSize: 21, fontWeight: '900', marginTop: 3 }, monthNav: { flexDirection: 'row', alignItems: 'center', gap: 6 }, navButton: { width: 38, height: 38, borderRadius: 12, borderWidth: 1, borderColor: palette.line, alignItems: 'center', justifyContent: 'center' }, navText: { color: palette.ink, fontSize: 27, lineHeight: 28 }, todayButton: { height: 38, borderRadius: 12, backgroundColor: palette.accentSoft, paddingHorizontal: 11, alignItems: 'center', justifyContent: 'center' }, todayText: { color: palette.accent, fontSize: 12, fontWeight: '900' },
  legend: { flexDirection: 'row', flexWrap: 'wrap', gap: 12 }, legendItem: { flexDirection: 'row', alignItems: 'center', gap: 5 }, legendDot: { width: 8, height: 8, borderRadius: 4 }, legendText: { color: palette.muted, fontSize: 10, fontWeight: '800' }, weekRow: { flexDirection: 'row' }, weekday: { width: '14.285%', textAlign: 'center', color: palette.muted, fontSize: 10, fontWeight: '900' }, calendarGrid: { flexDirection: 'row', flexWrap: 'wrap' },
  dayCell: { width: '14.285%', minHeight: 44, aspectRatio: .82, alignItems: 'center', justifyContent: 'center', gap: 3 },
  outsideDay: { opacity: .32 },
  pastDay: { opacity: .25 },
  dayBadge: { width: 30, height: 30, borderRadius: 15, alignItems: 'center', justifyContent: 'center' },
  selectedDay: { backgroundColor: palette.accent },
  rangeStart: { borderColor: palette.accent, borderWidth: 2, backgroundColor: palette.accentSoft },
  modeRow: { flexDirection: 'row', gap: 4, borderRadius: 10, backgroundColor: palette.canvas, padding: 3 },
  modeTab: { flex: 1, minHeight: 38, alignItems: 'center', justifyContent: 'center', borderRadius: 7 },
  modeSelected: { backgroundColor: palette.accentSoft },
  selectionBar: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: 8 },
  selectionAction: { minHeight: 40, justifyContent: 'center', paddingHorizontal: 7 },
  clearText: { color: palette.muted, fontSize: 12, fontWeight: '800' },
  skippedDates: { gap: 8 },
  dayNumber: { color: palette.ink, fontSize: 13, fontWeight: '800' },
  selectedDayText: { color: palette.canvas },
  daySignals: { minHeight: 4, flexDirection: 'row', gap: 2 },
  signal: { width: 4, height: 4, borderRadius: 2 },
  selectedCard: { gap: 11 }, selectedTitle: { color: palette.ink, fontSize: 17, fontWeight: '900', marginTop: 3 }, selectedCount: { minWidth: 31, height: 31, borderRadius: 10, backgroundColor: palette.accentSoft, textAlign: 'center', textAlignVertical: 'center', color: palette.accent, fontWeight: '900', paddingTop: 6 }, dateItem: { borderTopWidth: 1, borderTopColor: palette.line, paddingTop: 10, flexDirection: 'row', alignItems: 'center', gap: 10 }, dateMark: { width: 9, height: 34, borderRadius: 5 }, itemTitle: { color: palette.ink, fontWeight: '900' }, help: { color: palette.muted, fontSize: 12, lineHeight: 18 },
  formCard: { gap: 14 }, twoColumn: { flexDirection: 'row', alignItems: 'flex-start', gap: 10 }, column: { flex: 1 },
  slotCard: { flexDirection: 'row', alignItems: 'center', gap: 12 }, slotDate: { width: 52, height: 58, borderRadius: 14, backgroundColor: palette.accentSoft, alignItems: 'center', justifyContent: 'center' }, slotMonth: { color: palette.accent, fontSize: 9, fontWeight: '900' }, slotDay: { color: palette.accent, fontSize: 21, fontWeight: '900' }, slotCopy: { flex: 1, gap: 3 }, slotHeading: { flexDirection: 'row', alignItems: 'center', gap: 7 }, slotName: { color: palette.ink, fontSize: 15, fontWeight: '900', flex: 1 }, bookingText: { color: palette.muted, fontSize: 11, fontWeight: '700' }, status: { borderRadius: 999, paddingHorizontal: 8, paddingVertical: 4 }, statusText: { fontSize: 9, fontWeight: '900', textTransform: 'uppercase' }, removeButton: { alignSelf: 'stretch', justifyContent: 'center', paddingHorizontal: 3 }, removeText: { color: palette.red, fontSize: 11, fontWeight: '900' },
});
