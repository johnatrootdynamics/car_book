import { router, Stack, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { SymbolView } from 'expo-symbols';
import { useVideoPlayer, VideoView } from 'expo-video';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Alert, Image, Modal, Pressable, ScrollView, StyleSheet, Switch, Text, View } from 'react-native';

import { NativeDateTimeField } from '@/components/planning';
import { EventSectionNav } from '@/components/EventSectionNav';
import { Button, Card, Empty, Field, Loading, Screen, SectionTitle, ui } from '@/components/ui';
import { dateFromValue, dateValue } from '@/lib/calendar';
import { eventDate, money } from '@/lib/format';
import { palette } from '@/lib/theme';
import type { TrackEvent } from '@/lib/types';
import { useAuth } from '@/providers/AuthProvider';

type Action = 'general' | 'participants' | 'schedule' | 'lanes' | 'live' | 'history' | 'analytics';
type General = {
  name: string; date: string; start_time: string; end_time: string;
  driver_price: number; spectator_price: number; vendor_price: number;
  driver_capacity: number; spectator_capacity: number; vendor_capacity: number;
  run_voting_enabled: boolean; thumbnail_url?: string | null;
  layout: Layout; layouts: Layout[];
  waiver?: {
    current_id: number | null; title: string | null; revision: number; warning: string;
    options: { id: number; title: string }[];
  };
};
type Layout = { id: number | null; name: string; image_url?: string | null };
type Participant = {
  registration_id: number; user_id: number; name: string; email: string;
  car: { id: number; label: string }; driver_class: string; checked_in_at?: string | null;
  waiver_status: 'signed' | 'not_required' | 'missing';
  inspection_status: 'passed' | 'needs_attention' | 'not_started';
};
type Slot = { id: number; class_code: string; start_time: string; end_time: string };
type Lane = { id: number; name: string; description: string };
type RunParticipant = {
  car_id: number; car: { label: string; color?: string | null }; driver_id: number;
  driver: string; driver_initials: string; driver_image_url?: string | null;
  car_image_url?: string | null; entered_at: string; exited_at?: string | null;
};
type RunVote = 1 | -1;
type RunVotes = { up: number; down: number; mine?: RunVote | null };
type Run = {
  id: number; status?: string; started_at: string; ended_at?: string | null;
  participants: RunParticipant[]; votes?: RunVotes;
  videos?: { id: number; name: string; source_key: string; status: string; url?: string | null }[];
};
type Replay = { id: number; name: string; url: string };
type RunPlayback = { title: string; replays: Replay[] };
type LiveCar = RunParticipant & { run_id?: number | null; scanner?: string | null; eligible: boolean; eligibility_reason?: string | null };
type OperationData = {
  event: TrackEvent;
  general?: General;
  participants?: Participant[];
  schedule?: { start_time?: string | null; end_time?: string | null; classes: string[]; can_edit: boolean; slots: Slot[] };
  lanes?: Lane[];
  live?: { count: number; cars: LiveCar[]; runs: Run[]; active_run?: Run | null; active_runs?: Run[]; voting_enabled?: boolean };
  history?: { runs: Run[]; voting_enabled?: boolean };
  analytics?: { total_signups: number; checked_in: number; signup_trend: { day: string; count: number }[]; class_counts: { class_code: string; count: number }[] };
};

const actionCopy: Record<Action, { eyebrow: string; title: string; subtitle: string }> = {
  general: { eyebrow: 'Event setup', title: 'General & pricing', subtitle: 'Details, admission, capacity, and the driver waiver.' },
  participants: { eyebrow: 'Event roster', title: 'Participants', subtitle: 'Driver, waiver, check-in, and inspection status in one place.' },
  schedule: { eyebrow: 'Track plan', title: 'Schedule', subtitle: 'Class run windows for this event.' },
  lanes: { eyebrow: 'Staging', title: 'Lineup lanes', subtitle: 'Publish the order and instructions drivers see before track entry.' },
  live: { eyebrow: 'Live operations', title: 'Cars on track', subtitle: 'Automatically refreshes while this screen is open.' },
  history: { eyebrow: 'Event archive', title: 'Run history', subtitle: 'Saved runs, drivers, audience votes, and videos.' },
  analytics: { eyebrow: 'Event performance', title: 'Analytics', subtitle: 'Registration activity and driver class distribution.' },
};

export default function EventOperationScreen() {
  const params = useLocalSearchParams<{ id: string; action: string }>();
  const action = params.action as Action;
  const { account, api } = useAuth();
  const attendeeView = account?.type === 'user' && (action === 'live' || action === 'history');
  const [data, setData] = useState<OperationData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const validAction = Object.prototype.hasOwnProperty.call(actionCopy, action);

  const load = useCallback(async (silent = false) => {
    if (!validAction) return;
    if (!silent) setLoading(true);
    setError('');
    try {
      const path = attendeeView ? `/driver/events/${params.id}/${action}` : `/staff/events/${params.id}/operations/${action}`;
      const body = await api<OperationData>(path);
      setData(body);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Unable to load this event tool.');
    } finally {
      if (!silent) setLoading(false);
    }
  }, [action, api, attendeeView, params.id, validAction]);

  useFocusEffect(useCallback(() => {
    let busy = true;
    load().finally(() => { busy = false; });
    if (action !== 'live') return undefined;
    const timer = setInterval(() => {
      if (busy) return;
      busy = true;
      load(true).finally(() => { busy = false; });
    }, 2000);
    return () => clearInterval(timer);
  }, [action, load]));

  if (!validAction) return <Screen><Empty title="Event tool unavailable" detail="That event action is not available in this app." /></Screen>;
  if (loading && !data) return <Loading />;
  if (!data) return <Screen><Empty title="Unable to load event tool" detail={error || 'Try again in a moment.'} /><Button title="Try again" onPress={() => load()} /></Screen>;
  const copy = actionCopy[action];

  const eventSection = action === 'live' || action === 'history' ? action : null;
  const endedLive = action === 'live' && data.event.has_ended;
  return <Screen header={eventSection ? <EventSectionNav eventId={String(data.event.id)} active={eventSection} /> : undefined}>
    {eventSection ? <Stack.Screen options={{ title: 'Event details' }} /> : null}
    {endedLive ? <Card style={styles.eventEnded}>
      <View style={styles.endedHeading}>
        <SymbolView name={{ ios: 'flag.checkered', android: 'flag', web: 'flag' }} tintColor={palette.warning} size={24} accessible={false} />
        <View style={styles.endedCopy}>
          <Text accessibilityRole="header" style={styles.endedTitle}>Event ended</Text>
          <Text style={styles.eventName}>{data.event.name} · {eventDate(data.event.date)}</Text>
        </View>
      </View>
      <Button title="View Run History" tone="secondary" onPress={() => router.replace({
        pathname: '/event-tools/[id]/[action]', params: { id: String(data.event.id), action: 'history' },
      })} />
    </Card> : <View style={styles.heading}>
      <Text style={styles.eyebrow}>{attendeeView && action === 'live' ? 'LIVE TRACK' : copy.eyebrow.toUpperCase()}</Text>
      <Text style={styles.title}>{copy.title}</Text>
      <Text style={styles.eventName}>{data.event.name} · {eventDate(data.event.date)}</Text>
      <Text style={styles.subtitle}>{copy.subtitle}</Text>
    </View>}
    {error ? <Notice tone="error" text={error} /> : null}
    {action === 'general' && data.general ? <GeneralPanel eventId={params.id} data={data} onData={setData} /> : null}
    {action === 'participants' && data.participants ? <ParticipantsPanel eventId={params.id} data={data} onData={setData} /> : null}
    {action === 'schedule' && data.schedule ? <SchedulePanel eventId={params.id} data={data} onData={setData} /> : null}
    {action === 'lanes' && data.lanes ? <LanesPanel eventId={params.id} data={data} onData={setData} /> : null}
    {action === 'live' && data.live && !endedLive ? <LivePanel data={data} /> : null}
    {action === 'history' && data.history ? <HistoryPanel data={data} /> : null}
    {action === 'analytics' && data.analytics ? <AnalyticsPanel data={data} /> : null}
  </Screen>;
}

function GeneralPanel({ eventId, data, onData }: PanelProps) {
  const { api } = useAuth();
  const general = data.general!;
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [form, setForm] = useState(() => generalForm(general));
  useEffect(() => setForm(generalForm(general)), [general]);
  const update = (key: keyof typeof form, value: string | boolean | number | null) => setForm(current => ({ ...current, [key]: value }));
  const save = async () => {
    setSaving(true); setError('');
    try {
      const body = await api<OperationData>(`/staff/events/${eventId}/operations/general`, { method: 'PATCH', body: JSON.stringify(form) });
      onData(body); setEditing(false);
    } catch (caught) { setError(caught instanceof Error ? caught.message : 'Unable to save event.'); }
    finally { setSaving(false); }
  };
  if (editing) return <>
    <Card style={styles.formCard}>
      <LabeledField label="Event name" value={String(form.name)} onChangeText={value => update('name', value)} />
      <NativeDateTimeField label="Event date" mode="date" value={dateFromValue(form.date)} onChange={value => value && update('date', dateValue(value))} />
      <ScheduleTimeField label="Start time" value={form.start_time} onChange={value => update('start_time', value)} />
      <ScheduleTimeField label="End time" value={form.end_time} onChange={value => update('end_time', value)} />
      <SectionTitle title="Admission pricing" />
      <View style={styles.twoColumn}><View style={styles.column}><LabeledField label="Driver" value={String(form.driver_price)} onChangeText={value => update('driver_price', value)} keyboardType="decimal-pad" /></View><View style={styles.column}><LabeledField label="Spectator" value={String(form.spectator_price)} onChangeText={value => update('spectator_price', value)} keyboardType="decimal-pad" /></View></View>
      <LabeledField label="Vendor representative" value={String(form.vendor_price)} onChangeText={value => update('vendor_price', value)} keyboardType="decimal-pad" />
      <SectionTitle title="Ticket limits" />
      <Text style={styles.hint}>Use 0 for unlimited.</Text>
      <View style={styles.twoColumn}><View style={styles.column}><LabeledField label="Drivers" value={String(form.driver_capacity)} onChangeText={value => update('driver_capacity', value)} keyboardType="number-pad" /></View><View style={styles.column}><LabeledField label="Spectators" value={String(form.spectator_capacity)} onChangeText={value => update('spectator_capacity', value)} keyboardType="number-pad" /></View></View>
      <LabeledField label="Vendor representatives" value={String(form.vendor_capacity)} onChangeText={value => update('vendor_capacity', value)} keyboardType="number-pad" />
      <SectionTitle title="Track layout" />
      <View style={styles.choices}>{[{ id: null, name: 'Default' }, ...general.layouts].map(layout => <Choice key={layout.id ?? 'default'} label={layout.name} selected={form.layout_id === layout.id} onPress={() => update('layout_id', layout.id)} />)}</View>
      <View style={styles.switchRow}><View style={{ flex: 1 }}><Text style={styles.cardTitle}>Audience run voting</Text><Text style={ui.body}>Ticketed attendees can rate each run once.</Text></View><Switch value={Boolean(form.run_voting_enabled)} onValueChange={value => update('run_voting_enabled', value)} trackColor={{ false: '#D0D5DD', true: palette.accent }} thumbColor={form.run_voting_enabled ? palette.accent : '#F2F4F7'} /></View>
    </Card>
    {error ? <Notice tone="error" text={error} /> : null}
    <Button title={saving ? 'Saving event…' : 'Save event'} onPress={save} disabled={saving} />
    <Button title="Cancel" tone="secondary" onPress={() => { setForm(generalForm(general)); setEditing(false); setError(''); }} disabled={saving} />
  </>;
  return <>
    <Card style={styles.summaryCard}>
      <View style={ui.between}><Text style={styles.cardTitle}>{general.name}</Text>{data.event.type === 'private' ? <Pill text="Private rental" tone="neutral" /> : <Pressable onPress={() => setEditing(true)}><Text style={styles.actionText}>Edit</Text></Pressable>}</View>
      <DetailRow label="Date" value={eventDate(general.date)} />
      <DetailRow label="Time" value={`${clockLabel(general.start_time)} – ${clockLabel(general.end_time)}`} />
      <DetailRow label="Layout" value={general.layout.name} />
      {general.waiver ? <EventWaiverRow eventId={eventId} waiver={general.waiver} onData={onData} /> : null}
      <DetailRow label="Run voting" value={general.run_voting_enabled ? 'Enabled' : 'Off'} />
      {general.layout.image_url ? <Image source={{ uri: general.layout.image_url }} style={styles.layoutImage} /> : null}
    </Card>
    <SectionTitle title="Admission & capacity" />
    <View style={styles.statGrid}>
      <Stat label="Driver" value={money(general.driver_price)} detail={capacityLabel(general.driver_capacity, data.event.availability?.driver)} />
      <Stat label="Spectator" value={money(general.spectator_price)} detail={capacityLabel(general.spectator_capacity, data.event.availability?.spectator)} />
      <Stat label="Vendor" value={money(general.vendor_price)} detail={capacityLabel(general.vendor_capacity, data.event.availability?.vendor)} />
    </View>
  </>;
}

function EventWaiverRow({ eventId, waiver, onData }: {
  eventId: string;
  waiver: NonNullable<General['waiver']>;
  onData: PanelProps['onData'];
}) {
  const { api } = useAuth();
  const [editing, setEditing] = useState(false);
  const [selected, setSelected] = useState<number>();
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const options = waiver.options.filter(option => option.id !== waiver.current_id);

  async function replace() {
    if (selected === undefined || saving) return;
    setSaving(true);
    setError('');
    try {
      const body = await api<OperationData>(`/staff/events/${eventId}/operations/waiver`, {
        method: 'PATCH',
        body: JSON.stringify({ waiver_id: selected, waiver_revision: waiver.revision, confirm_waiver_reset: true }),
      });
      onData(body);
      setEditing(false);
      setSelected(undefined);
      setMessage('Waiver replaced.');
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Could not replace the waiver.');
    } finally {
      setSaving(false);
    }
  }

  function close() {
    if (saving) return;
    setEditing(false);
    setSelected(undefined);
    setError('');
  }

  return <>
    <View style={[styles.detailRow, styles.waiverRow]}>
      <Text style={ui.body}>Driver waiver</Text>
      <View style={styles.waiverValue}>
        <Text style={styles.detailValue}>{waiver.title ?? 'No waiver assigned'}</Text>
        {options.length ? <Pressable accessibilityRole="button" accessibilityLabel="Change driver waiver"
          hitSlop={8} onPress={() => { setEditing(true); setMessage(''); }}>
          <Text style={styles.actionText}>Change</Text>
        </Pressable> : null}
      </View>
    </View>
    {message ? <Text style={styles.waiverSuccess} accessibilityLiveRegion="polite">{message}</Text> : null}
    {editing ? <Modal transparent visible animationType="fade" onRequestClose={close}>
      <View style={styles.waiverBackdrop}>
        <Card style={styles.waiverDialog}>
          <ScrollView style={styles.waiverScroll} contentContainerStyle={styles.waiverContent}
            accessibilityViewIsModal>
            <Text accessibilityRole="header" style={styles.cardTitle}>Change driver waiver</Text>
            <View>
              <Text style={ui.label}>New waiver</Text>
              <View style={styles.waiverChoices} accessibilityRole="radiogroup">
                {options.map(option => <Pressable key={option.id} accessibilityRole="radio"
                  accessibilityState={{ checked: option.id === selected, disabled: saving }}
                  disabled={saving} onPress={() => setSelected(option.id)}
                  style={[styles.waiverChoice, selected === option.id && styles.waiverChoiceSelected]}>
                  <Text style={styles.waiverChoiceTitle}>{option.title}</Text>
                  <View style={[styles.waiverRadio, selected === option.id && styles.waiverRadioSelected]} />
                </Pressable>)}
              </View>
            </View>
            <View style={styles.waiverWarning}>
              <SymbolView name={{ ios: 'exclamationmark.triangle', android: 'warning', web: 'warning' }}
                tintColor={palette.warning} size={17} accessible={false} />
              <Text style={styles.waiverWarningText}>{waiver.warning}</Text>
            </View>
            {error ? <Notice tone="error" text={error} /> : null}
            <View style={styles.waiverActions}>
              <View style={styles.column}><Button title="Cancel" tone="secondary" disabled={saving} onPress={close} /></View>
              <View style={styles.column}><Button title={saving ? 'Replacing…' : 'Replace waiver'} tone="danger"
                disabled={saving || selected === undefined} onPress={replace} /></View>
            </View>
          </ScrollView>
        </Card>
      </View>
    </Modal> : null}
  </>;
}

function ParticipantsPanel({ eventId, data, onData }: PanelProps) {
  const { api } = useAuth();
  const [query, setQuery] = useState('');
  const [busy, setBusy] = useState<number | null>(null);
  const [error, setError] = useState('');
  const participants = useMemo(() => data.participants!.filter(item => `${item.name} ${item.email} ${item.car.label}`.toLowerCase().includes(query.trim().toLowerCase())), [data.participants, query]);
  const checkIn = async (participant: Participant) => {
    setBusy(participant.registration_id); setError('');
    try {
      const body = await api<OperationData>(`/staff/events/${eventId}/participants/${participant.registration_id}/check-in`, { method: 'POST' });
      onData(body);
    } catch (caught) { setError(caught instanceof Error ? caught.message : 'Unable to check in driver.'); }
    finally { setBusy(null); }
  };
  return <>
    <Field placeholder="Search name, email, or vehicle" value={query} onChangeText={setQuery} autoCapitalize="none" autoCorrect={false} />
    <Text style={styles.resultCount}>{participants.length} of {data.participants!.length} drivers</Text>
    {error ? <Notice tone="error" text={error} /> : null}
    {participants.length ? participants.map(participant => {
      const waiverReady = ['signed', 'not_required'].includes(participant.waiver_status);
      return <Card key={participant.registration_id} style={styles.personCard}>
        <Pressable onPress={() => router.push({ pathname: '/staff/driver/[id]', params: { id: String(participant.user_id) } })} style={styles.personHead}>
          <Avatar label={participant.name} />
          <View style={{ flex: 1 }}><View style={ui.between}><Text style={styles.personName}>{participant.name}</Text><Pill text={`Class ${participant.driver_class}`} tone="neutral" /></View><Text style={ui.body}>{participant.car.label}</Text><Text style={styles.personEmail}>{participant.email}</Text></View>
          <Text style={styles.arrow}>›</Text>
        </Pressable>
        <View style={styles.statusLine}><Pill text={participant.checked_in_at ? '✓ Checked in' : waiverReady ? 'Ready to check in' : 'Waiver needed'} tone={participant.checked_in_at ? 'success' : waiverReady ? 'neutral' : 'danger'} />
          {participant.checked_in_at && !waiverReady ? <Pill text="Waiver needed" tone="danger" /> : null}
          <Pill text={inspectionLabel(participant.inspection_status)} tone={participant.inspection_status === 'passed' ? 'success' : participant.inspection_status === 'needs_attention' ? 'danger' : 'neutral'} /></View>
        {!participant.checked_in_at ? <Button title={busy === participant.registration_id ? 'Checking in…' : waiverReady ? 'Check in driver' : 'Waiver required'} onPress={() => checkIn(participant)} disabled={!waiverReady || busy !== null} /> : <Button title={participant.inspection_status === 'not_started' ? 'Inspect vehicle' : 'Review inspection'} tone="secondary" disabled={!waiverReady} onPress={() => router.push(`/inspection/${participant.registration_id}`)} />}
      </Card>;
    }) : <Empty title="No matching drivers" detail="Try a different name, email, or vehicle." />}
  </>;
}

function SchedulePanel({ eventId, data, onData }: PanelProps) {
  const { api } = useAuth();
  const schedule = data.schedule!;
  const [editing, setEditing] = useState<Slot | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState({ class_code: schedule.classes[0] || '', start_time: schedule.start_time || '', end_time: schedule.end_time || '' });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const openForm = (slot?: Slot) => { setEditing(slot || null); setForm(slot ? { class_code: slot.class_code, start_time: slot.start_time, end_time: slot.end_time } : { class_code: schedule.classes[0] || '', start_time: schedule.start_time || '', end_time: schedule.end_time || '' }); setShowForm(true); setError(''); };
  const save = async () => {
    setBusy(true); setError('');
    try {
      const body = await api<OperationData>(`/staff/events/${eventId}/operations/schedule`, { method: 'POST', body: JSON.stringify({ ...form, slot_id: editing?.id }) });
      onData(body); setShowForm(false); setEditing(null);
    } catch (caught) { setError(caught instanceof Error ? caught.message : 'Unable to save schedule slot.'); }
    finally { setBusy(false); }
  };
  const remove = (slot: Slot) => Alert.alert('Delete schedule slot?', `Class ${slot.class_code} · ${clockLabel(slot.start_time)} – ${clockLabel(slot.end_time)}`, [{ text: 'Cancel', style: 'cancel' }, { text: 'Delete', style: 'destructive', onPress: async () => { setBusy(true); setError(''); try { const body = await api<OperationData>(`/staff/events/${eventId}/operations/schedule/${slot.id}`, { method: 'DELETE' }); onData(body); } catch (caught) { setError(caught instanceof Error ? caught.message : 'Unable to delete slot.'); } finally { setBusy(false); } } }]);
  if (showForm) return <>
    <Card style={styles.formCard}>
      <Text style={styles.cardTitle}>{editing ? 'Edit class slot' : 'Add class slot'}</Text>
      <Text style={styles.hint}>Event window: {clockLabel(schedule.start_time)} – {clockLabel(schedule.end_time)}</Text>
      <Text style={ui.label}>Driver class</Text>
      <View style={styles.choices}>{schedule.classes.map(value => <Choice key={value} label={`Class ${value}`} selected={form.class_code === value} onPress={() => setForm(current => ({ ...current, class_code: value }))} />)}</View>
      <ScheduleTimeField label="Start time" value={form.start_time} onChange={value => setForm(current => ({ ...current, start_time: value }))} />
      <ScheduleTimeField label="End time" value={form.end_time} onChange={value => setForm(current => ({ ...current, end_time: value }))} />
    </Card>
    {error ? <Notice tone="error" text={error} /> : null}
    <Button title={busy ? 'Saving slot…' : 'Save slot'} onPress={save} disabled={busy} />
    <Button title="Cancel" tone="secondary" onPress={() => setShowForm(false)} disabled={busy} />
  </>;
  return <>
    <Card style={styles.windowCard}><Text style={styles.smallCaps}>EVENT WINDOW</Text><Text style={styles.windowTime}>{clockLabel(schedule.start_time)} – {clockLabel(schedule.end_time)}</Text><Text style={ui.body}>{schedule.can_edit ? 'Office staff can edit the class plan.' : 'Read-only schedule set by office staff.'}</Text></Card>
    {error ? <Notice tone="error" text={error} /> : null}
    {schedule.classes.map(classCode => {
      const slots = schedule.slots.filter(slot => slot.class_code === classCode);
      return <Card key={classCode} style={styles.classCard}><View style={ui.between}><Pill text={`Class ${classCode}`} tone="neutral" /><Text style={styles.slotCount}>{slots.length ? `${slots.length} slot${slots.length === 1 ? '' : 's'}` : 'Not set'}</Text></View>{slots.map(slot => <View key={slot.id} style={styles.slotRow}><Text style={styles.slotTime}>{clockLabel(slot.start_time)} – {clockLabel(slot.end_time)}</Text>{schedule.can_edit ? <View style={styles.inlineActions}><Pressable onPress={() => openForm(slot)}><Text style={styles.actionText}>Edit</Text></Pressable><Pressable disabled={busy} onPress={() => remove(slot)}><Text style={styles.deleteText}>Delete</Text></Pressable></View> : null}</View>)}</Card>;
    })}
    {schedule.can_edit ? <Button title="Add schedule slot" onPress={() => openForm()} disabled={!schedule.start_time || !schedule.end_time || busy} /> : null}
  </>;
}

function LanesPanel({ eventId, data, onData }: PanelProps) {
  const { api } = useAuth();
  const [lanes, setLanes] = useState<Lane[]>(data.lanes!);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  useEffect(() => setLanes(data.lanes!), [data.lanes]);
  const change = (index: number, key: 'name' | 'description', value: string) => setLanes(current => current.map((lane, laneIndex) => laneIndex === index ? { ...lane, [key]: value } : lane));
  const move = (index: number, direction: -1 | 1) => setLanes(current => { const target = index + direction; if (target < 0 || target >= current.length) return current; const next = [...current]; [next[index], next[target]] = [next[target], next[index]]; return next; });
  const save = async () => { setBusy(true); setError(''); setNotice(''); try { const body = await api<OperationData>(`/staff/events/${eventId}/operations/lanes`, { method: 'PUT', body: JSON.stringify({ lanes }) }); onData(body); setNotice('Lineup lanes saved.'); } catch (caught) { setError(caught instanceof Error ? caught.message : 'Unable to save lanes.'); } finally { setBusy(false); } };
  return <>
    {notice ? <Notice tone="success" text={notice} /> : null}{error ? <Notice tone="error" text={error} /> : null}
    {lanes.length ? lanes.map((lane, index) => <Card key={lane.id} style={styles.laneCard}><View style={styles.laneNumber}><Text style={styles.laneNumberText}>{index + 1}</Text></View><View style={{ flex: 1, gap: 9 }}><LabeledField label="Lane name" value={lane.name} maxLength={80} onChangeText={value => change(index, 'name', value)} placeholder="Beginner drivers" /><LabeledField label="Instructions" value={lane.description} maxLength={240} onChangeText={value => change(index, 'description', value)} placeholder="Optional staging landmark" /><View style={styles.inlineActions}><Pressable disabled={index === 0} onPress={() => move(index, -1)}><Text style={[styles.actionText, index === 0 && styles.disabledText]}>Move up</Text></Pressable><Pressable disabled={index === lanes.length - 1} onPress={() => move(index, 1)}><Text style={[styles.actionText, index === lanes.length - 1 && styles.disabledText]}>Move down</Text></Pressable><Pressable onPress={() => setLanes(current => current.filter((_, laneIndex) => laneIndex !== index))}><Text style={styles.deleteText}>Remove</Text></Pressable></View></View></Card>) : <Empty title="No lanes yet" detail="Add the first lane to publish staging directions." />}
    <Button tone="secondary" title="Add lane" onPress={() => setLanes(current => current.length >= 20 ? current : [...current, { id: -Date.now(), name: '', description: '' }])} disabled={lanes.length >= 20 || busy} />
    <Button title={busy ? 'Saving lanes…' : 'Save lineup lanes'} onPress={save} disabled={busy} />
  </>;
}

function LiveRunVoting({ eventId, runId, votes, runLabel = `Run ${runId}` }: {
  eventId: number; runId: number; votes?: RunVotes; runLabel?: string;
}) {
  const { api } = useAuth();
  const submitting = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [receipt, setReceipt] = useState<RunVotes>();
  const score = votes?.mine ? votes : receipt ?? votes;
  const mine = score?.mine;

  async function submit(vote: RunVote) {
    if (submitting.current || mine) return;
    submitting.current = true;
    setBusy(true);
    setError('');
    try {
      const result = await api<{ votes: RunVotes }>(`/driver/events/${eventId}/runs/${runId}/vote`, {
        method: 'POST', body: JSON.stringify({ vote }),
      });
      setReceipt(result.votes);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Unable to record your vote.');
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  return <View style={styles.votePanel} accessibilityLiveRegion="polite">
    <View style={styles.voteButtons}>
      {([1, -1] as const).map(vote => {
        const label = vote === 1 ? 'Thumbs up' : 'Thumbs down';
        const total = (vote === 1 ? score?.up : score?.down) ?? 0;
        const selected = mine === vote;
        const positive = vote === 1;
        const color = positive ? palette.green : palette.red;
        return <Pressable
          key={vote}
          style={[
            styles.voteAction,
            { backgroundColor: positive ? palette.successFill : palette.dangerFill },
            selected && { borderColor: color },
            busy && styles.votePending,
          ]}
          accessibilityRole="button"
          accessibilityLabel={`${label}, ${runLabel}${mine ? `, ${total} ${total === 1 ? 'vote' : 'votes'}` : ''}`}
          accessibilityState={{ busy, disabled: busy || !!mine, selected }}
          disabled={busy || !!mine}
          onPress={() => void submit(vote)}
        >
          <SymbolView
            name={vote === 1
              ? { ios: selected ? 'hand.thumbsup.fill' : 'hand.thumbsup', android: 'thumb_up', web: 'thumb_up' }
              : { ios: selected ? 'hand.thumbsdown.fill' : 'hand.thumbsdown', android: 'thumb_down', web: 'thumb_down' }}
            tintColor={color}
            size={20}
            accessible={false}
          />
          {mine ? <Text style={styles.voteCount}>{total}</Text> : null}
        </Pressable>;
      })}
    </View>
    {error && !mine ? <Notice tone="error" text={error} /> : null}
  </View>;
}

function LiveCarPhoto({ uri, label }: { uri?: string | null; label: string }) {
  // Keep the loaded photo when polling returns a fresh signature for the same file.
  const [source] = useState(uri);
  const [failed, setFailed] = useState(false);
  return <View style={styles.liveCarPhoto}>
    {source && !failed ? <Image
      source={{ uri: source }}
      style={styles.liveCarPhotoImage}
      resizeMode="cover"
      accessibilityLabel={`Photo of ${label}`}
      onError={() => setFailed(true)}
    /> : <SymbolView
      name={{ ios: 'car.side.fill', android: 'directions_car', web: 'directions_car' }}
      size={25}
      tintColor={palette.muted}
      accessible={false}
    />}
  </View>;
}

function LivePanel({ data }: { data: OperationData }) {
  const live = data.live!;
  const [video, setVideo] = useState<RunPlayback | null>(null);
  const activeRuns = new Map((live.active_runs ?? (live.active_run ? [live.active_run] : [])).map(run => [run.id, run]));
  const carsByRun = new Map<number | null, LiveCar[]>();
  for (const car of live.cars) {
    const runId = car.run_id === undefined ? live.active_run?.id ?? null : car.run_id;
    const group = carsByRun.get(runId);
    if (group) group.push(car);
    else carsByRun.set(runId, [car]);
  }
  return <>
    <Card style={styles.liveCount}><Text style={styles.liveNumber}>{live.count}</Text><Text style={styles.liveLabel}>{live.count === 1 ? 'car on track' : 'cars on track'}</Text><View style={styles.liveDot} /></Card>
    <SectionTitle title="On track now" />
    {live.cars.length ? [...carsByRun].map(([runId, cars]) => {
      const run = runId == null ? undefined : activeRuns.get(runId);
      return <Card key={runId ?? 'unassigned'} style={styles.runCard}>
        {runId != null ? <View style={styles.runHeading}>
          <Text style={styles.runNumber}>Run #{runId}</Text>
          {run ? <Text style={styles.runTime}>{runClock(run.started_at)}</Text> : null}
        </View> : null}
        {cars.map(car => <View key={car.car_id} style={[styles.liveCar, !car.eligible && styles.warningCard]}>
          <Avatar label={car.driver} uri={car.driver_image_url} />
          <View style={{ flex: 1 }}>
            <Text style={styles.personName}>{car.driver}</Text>
            <Text style={ui.body}>{car.car.label}{car.car.color ? ` · ${car.car.color}` : ''}</Text>
            <Text style={styles.runTime}>In {runClock(car.entered_at)}{car.scanner ? ` · ${car.scanner}` : ''}</Text>
            {!car.eligible ? <Text style={styles.warningText}>⚠ {car.eligibility_reason || 'Not eligible for track entry'}</Text> : null}
          </View>
          <LiveCarPhoto
            key={car.car_image_url?.includes('X-Amz-Signature=') ? car.car_image_url.split('?')[0] : car.car_image_url}
            uri={car.car_image_url}
            label={car.car.label}
          />
        </View>)}
        {live.voting_enabled && run
          ? <LiveRunVoting eventId={data.event.id} runId={run.id} votes={run.votes} />
          : null}
      </Card>;
    }) : <Empty title="Track is clear" detail="Activated cars appear here as soon as they enter." />}
    <SectionTitle title="Previous runs" />
    {live.runs.length ? live.runs.map((run, index) => <RunCard key={run.id} run={run} number={live.runs.length - index} compact onReplay={setVideo}
      votingEventId={live.voting_enabled ? data.event.id : undefined} />) : <Empty title="No completed runs" detail="Completed sessions will appear here automatically." />}
    {video ? <RunVideo playback={video} onClose={() => setVideo(null)} /> : null}
  </>;
}

function HistoryPanel({ data }: { data: OperationData }) {
  const [video, setVideo] = useState<RunPlayback | null>(null);
  const { runs, voting_enabled: votingEnabled } = data.history!;
  return <>
    <Card style={styles.historySummary}><View><Text style={styles.smallCaps}>{eventDate(data.event.date)}</Text><Text style={styles.cardTitle}>{data.event.name}</Text></View><Text style={styles.historyCount}>{runs.length} run{runs.length === 1 ? '' : 's'}</Text></Card>
    {runs.length ? runs.map((run, index) => <RunCard key={run.id} run={run} number={runs.length - index} onReplay={setVideo}
      votingEventId={votingEnabled ? data.event.id : undefined} />) : <Empty title="No runs recorded" detail="Runs tied to this event will appear here." />}
    {video ? <RunVideo playback={video} onClose={() => setVideo(null)} /> : null}
  </>;
}

function AnalyticsPanel({ data }: { data: OperationData }) {
  const analytics = data.analytics!;
  const classMax = Math.max(1, ...analytics.class_counts.map(item => item.count));
  const signupMax = Math.max(1, ...analytics.signup_trend.map(item => item.count));
  return <>
    <View style={styles.statGrid}><Stat label="Registrations" value={String(analytics.total_signups)} /><Stat label="Checked in" value={String(analytics.checked_in)} /><Stat label="Arrival rate" value={`${analytics.total_signups ? Math.round(analytics.checked_in / analytics.total_signups * 100) : 0}%`} /></View>
    <SectionTitle title="Driver classes" />
    <Card style={styles.chartCard}>{analytics.class_counts.map(item => <Bar key={item.class_code} label={`Class ${item.class_code}`} value={item.count} max={classMax} />)}</Card>
    <SectionTitle title="Signups over time" />
    {analytics.signup_trend.length ? <Card style={styles.chartCard}>{analytics.signup_trend.map(item => <Bar key={item.day} label={shortDate(item.day)} value={item.count} max={signupMax} />)}</Card> : <Empty title="No signups yet" detail="Registration activity will appear here." />}
  </>;
}

function RunCard({ run, number, compact = false, onReplay, votingEventId }: {
  run: Run; number: number; compact?: boolean; onReplay: (playback: RunPlayback) => void; votingEventId?: number;
}) {
  const readyVideos = (run.videos ?? []).flatMap(video =>
    video.status === 'ready' && video.url ? [{ id: video.id, name: video.name, source: video.source_key, url: video.url }] : [],
  );
  const splitVideos = readyVideos.filter(video => video.source === 'split-screen');
  const replays = splitVideos.length ? splitVideos : readyVideos;
  const runLabel = `Run ${number}`;
  return <Card style={styles.runCard}>
    <View style={styles.runHeader}>
      <View style={styles.runHeading}>
        <Text style={styles.runNumber}>{runLabel}</Text>
        <Text style={styles.runTime}>
          {run.ended_at ? runTimeRange(run.started_at, run.ended_at) : `${runClock(run.started_at)} · Live`}
        </Text>
      </View>
      {replays.length ? <Pressable
        style={styles.replayIcon}
        accessibilityRole="button"
        accessibilityLabel={replays.length > 1 ? `Choose a replay for ${runLabel}` : `Watch replay for ${runLabel}`}
        onPress={() => onReplay({ title: runLabel, replays })}
      >
        <SymbolView name={{ ios: 'video.fill', android: 'videocam', web: 'videocam' }} tintColor={palette.accent} size={19} accessible={false} />
      </Pressable> : null}
    </View>
    {run.participants.map(participant => <View key={participant.car_id} style={styles.runDriver}>
      <Avatar label={participant.driver} uri={participant.driver_image_url} small />
      <View style={{ flex: 1 }}>
        <Text style={styles.driverName}>{participant.driver}</Text>
        <Text style={styles.driverCar}>{participant.car.label}</Text>
        {!compact ? <Text style={styles.runTime}>In {runClock(participant.entered_at)}{participant.exited_at ? ` · Out ${runClock(participant.exited_at)}` : ''}</Text> : null}
      </View>
    </View>)}
    {!replays.length && run.videos?.length
      ? <Text style={styles.videoStatus}>Video: {run.videos[0].status.replaceAll('_', ' ')}</Text>
      : null}
    {votingEventId != null
      ? <LiveRunVoting eventId={votingEventId} runId={run.id} votes={run.votes} runLabel={runLabel} />
      : run.votes ? <View style={[styles.voteLine, styles.runFooter]}>
      <Text style={styles.voteUp} accessibilityLabel={`${run.votes.up} thumbs up`}>👍 {run.votes.up}</Text>
      <Text style={styles.voteDown} accessibilityLabel={`${run.votes.down} thumbs down`}>👎 {run.votes.down}</Text>
    </View> : null}
  </Card>;
}

function RunVideo({ playback, onClose }: { playback: RunPlayback; onClose: () => void }) {
  const [selected, setSelected] = useState<Replay | undefined>(
    playback.replays.length === 1 ? playback.replays[0] : undefined,
  );
  return <Modal visible animationType="slide" presentationStyle="pageSheet" onRequestClose={onClose}>
    <View style={styles.videoModal}>
      <View style={ui.between}>
        <Text style={styles.videoTitle}>{selected ? `${playback.title} · ${selected.name}` : `${playback.title} replays`}</Text>
        <Pressable onPress={onClose} accessibilityRole="button"><Text style={styles.actionText}>Done</Text></Pressable>
      </View>
      {selected ? <RunVideoPlayer url={selected.url} /> : <ScrollView contentContainerStyle={styles.waiverChoices}>
        {playback.replays.map(replay => <Button key={replay.id} title={replay.name} tone="secondary" onPress={() => setSelected(replay)} />)}
      </ScrollView>}
    </View>
  </Modal>;
}

function RunVideoPlayer({ url }: { url: string }) {
  const player = useVideoPlayer(url, instance => instance.play());
  return <VideoView player={player} style={styles.video} nativeControls contentFit="contain" fullscreenOptions={{ enable: true }} />;
}

type PanelProps = { eventId: string; data: OperationData; onData: (data: OperationData) => void };
function generalForm(general: General) { return { name: general.name, date: general.date, start_time: general.start_time || '', end_time: general.end_time || '', driver_price: String(general.driver_price), spectator_price: String(general.spectator_price), vendor_price: String(general.vendor_price), driver_capacity: String(general.driver_capacity), spectator_capacity: String(general.spectator_capacity), vendor_capacity: String(general.vendor_capacity), layout_id: general.layout.id, run_voting_enabled: general.run_voting_enabled }; }
function Notice({ tone, text }: { tone: 'success' | 'error'; text: string }) { return <View style={[styles.notice, tone === 'success' ? styles.successNotice : styles.errorNotice]}><Text style={[styles.noticeText, tone === 'success' ? styles.successText : styles.errorText]}>{text}</Text></View>; }
function LabeledField({ label, ...props }: { label: string } & React.ComponentProps<typeof Field>) { return <View><Text style={ui.label}>{label}</Text><Field {...props} /></View>; }
function DetailRow({ label, value }: { label: string; value: string }) { return <View style={styles.detailRow}><Text style={ui.body}>{label}</Text><Text style={styles.detailValue}>{value}</Text></View>; }
function Choice({ label, selected, onPress }: { label: string; selected: boolean; onPress: () => void }) { return <Pressable onPress={onPress} style={[styles.choice, selected && styles.choiceSelected]}><Text style={[styles.choiceText, selected && styles.choiceTextSelected]}>{label}</Text></Pressable>; }
function Pill({ text, tone }: { text: string; tone: 'success' | 'danger' | 'neutral' }) { return <View style={[styles.pill, tone === 'success' ? styles.pillSuccess : tone === 'danger' ? styles.pillDanger : styles.pillNeutral]}><Text style={[styles.pillText, tone === 'success' ? styles.pillSuccessText : tone === 'danger' ? styles.pillDangerText : styles.pillNeutralText]}>{text}</Text></View>; }
function Stat({ label, value, detail }: { label: string; value: string; detail?: string }) { return <Card style={styles.stat}><Text style={styles.statLabel}>{label}</Text><Text style={styles.statValue}>{value}</Text>{detail ? <Text style={styles.statDetail}>{detail}</Text> : null}</Card>; }
function Avatar({ label, uri, small = false }: { label: string; uri?: string | null; small?: boolean }) { const size = small ? styles.avatarSmall : null; return <View style={[styles.avatar, size]}>{uri ? <Image source={{ uri }} style={styles.avatarImage} /> : <Text style={[styles.avatarText, small && styles.avatarTextSmall]}>{initials(label)}</Text>}</View>; }
function Bar({ label, value, max }: { label: string; value: number; max: number }) { return <View style={styles.barRow}><View style={ui.between}><Text style={styles.barLabel}>{label}</Text><Text style={styles.barValue}>{value}</Text></View><View style={styles.barTrack}><View style={[styles.barFill, { width: `${Math.max(value ? 8 : 0, value / max * 100)}%` }]} /></View></View>; }
function initials(value: string) { return value.split(/\s+/).filter(Boolean).slice(0, 2).map(part => part[0]).join('').toUpperCase(); }
function ScheduleTimeField({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) {
  const selected = value ? new Date(`2000-01-01T${value.slice(0, 5)}:00`) : null;
  return <NativeDateTimeField label={label} mode="time" value={selected}
    onChange={next => next && onChange(next.toTimeString().slice(0, 5))} />;
}

function clockLabel(value?: string | null) { if (!value) return 'Not set'; const [hourValue, minute = '00'] = value.slice(0, 5).split(':'); const hour = Number(hourValue); return `${hour % 12 || 12}:${minute} ${hour < 12 ? 'AM' : 'PM'}`; }
function runClock(value: string) { const normalized = /Z$|[+-]\d\d:\d\d$/.test(value) ? value : `${value}Z`; return new Date(normalized).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' }); }
function runTimeRange(start: string, end: string) {
  const from = runClock(start);
  const until = runClock(end);
  const period = /\s+(AM|PM)$/.exec(until)?.[0];
  if (from === until) return until;
  const startLabel = period && from.endsWith(period) ? from.slice(0, -period.length) : from;
  return `${startLabel}–${until}`;
}
function shortDate(value: string) { return new Date(`${value}T12:00:00Z`).toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' }); }
function capacityLabel(capacity: number, availability?: { remaining?: number | null; unlimited?: boolean }) { return capacity === 0 || availability?.unlimited ? 'Unlimited' : `${availability?.remaining ?? capacity} of ${capacity} left`; }
function inspectionLabel(status: Participant['inspection_status']) { return status === 'passed' ? '✓ Inspection passed' : status === 'needs_attention' ? 'Inspection needs work' : 'Not inspected'; }

const styles = StyleSheet.create({
  eventEnded: { gap: 14, borderLeftWidth: 4, borderColor: palette.warning, backgroundColor: palette.warningSoft },
  endedHeading: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  endedCopy: { flex: 1 },
  endedTitle: { color: palette.warning, fontSize: 22, fontWeight: '900' },
  heading: { gap: 4, paddingVertical: 3 }, eyebrow: { color: palette.accent, fontSize: 11, fontWeight: '900', letterSpacing: 1.2 }, title: { color: palette.ink, fontSize: 29, fontWeight: '900' }, eventName: { color: palette.ink, fontSize: 14, fontWeight: '800', marginTop: 2 }, subtitle: { color: palette.muted, fontSize: 14, lineHeight: 20, marginTop: 2 },
  notice: { borderRadius: 14, padding: 14 }, successNotice: { backgroundColor: palette.greenSoft }, errorNotice: { backgroundColor: palette.redSoft }, noticeText: { fontWeight: '800', lineHeight: 19 }, successText: { color: palette.green }, errorText: { color: palette.red },
  summaryCard: { gap: 2 }, cardTitle: { color: palette.ink, fontSize: 17, fontWeight: '900' }, actionText: { color: palette.accent, fontWeight: '900' }, deleteText: { color: palette.red, fontWeight: '900' }, disabledText: { color: palette.muted }, detailRow: { flexDirection: 'row', justifyContent: 'space-between', gap: 15, paddingTop: 12, marginTop: 10, borderTopWidth: 1, borderTopColor: palette.line }, detailValue: { color: palette.ink, fontWeight: '800', textAlign: 'right', flexShrink: 1 }, layoutImage: { width: '100%', height: 180, borderRadius: 14, marginTop: 14, resizeMode: 'cover' },
  formCard: { gap: 14 }, twoColumn: { flexDirection: 'row', gap: 10 }, column: { flex: 1 }, hint: { color: palette.muted, fontSize: 12, lineHeight: 17 }, choices: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 }, choice: { borderWidth: 1, borderColor: palette.line, backgroundColor: palette.surface, borderRadius: 999, paddingHorizontal: 13, paddingVertical: 9 }, choiceSelected: { borderColor: palette.accent, backgroundColor: palette.accentSoft }, choiceText: { color: palette.muted, fontWeight: '800' }, choiceTextSelected: { color: palette.accent }, switchRow: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingTop: 4 },
  waiverRow: { alignItems: 'center' },
  waiverValue: { flex: 1, gap: 10, flexDirection: 'row', alignItems: 'center', justifyContent: 'flex-end' },
  waiverSuccess: { color: palette.green, fontSize: 12, textAlign: 'right', marginTop: 4 },
  waiverBackdrop: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: 18, backgroundColor: 'rgba(4, 10, 20, .72)' },
  waiverDialog: { width: '100%', maxWidth: 440, maxHeight: '88%', borderRadius: 10 },
  waiverScroll: { flexGrow: 0 },
  waiverContent: { gap: 14 },
  waiverChoices: { gap: 6 },
  waiverChoice: { flexDirection: 'row', alignItems: 'center', gap: 12, minHeight: 45, paddingVertical: 9, paddingHorizontal: 12, borderRadius: 6, borderWidth: 1, borderColor: palette.line, backgroundColor: palette.canvas },
  waiverChoiceSelected: { borderColor: palette.accent, backgroundColor: palette.accentSoft },
  waiverChoiceTitle: { flex: 1, color: palette.ink, fontSize: 14, fontWeight: '700' },
  waiverRadio: { width: 17, height: 17, borderRadius: 9, borderWidth: 1, borderColor: palette.muted },
  waiverRadioSelected: { borderWidth: 5, borderColor: palette.accent },
  waiverWarning: { flexDirection: 'row', gap: 8, padding: 10, borderRadius: 7, backgroundColor: palette.warningSoft },
  waiverWarningText: { flex: 1, color: palette.warning, fontSize: 13, lineHeight: 19 },
  waiverActions: { flexDirection: 'row', gap: 8 },
  statGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 9 }, stat: { flexGrow: 1, minWidth: '30%', padding: 14 }, statLabel: { color: palette.muted, fontSize: 11, fontWeight: '900', textTransform: 'uppercase', letterSpacing: .6 }, statValue: { color: palette.ink, fontSize: 21, fontWeight: '900', marginTop: 5 }, statDetail: { color: palette.muted, fontSize: 11, marginTop: 2 },
  resultCount: { color: palette.muted, fontSize: 12, fontWeight: '800' }, personCard: { gap: 13 }, personHead: { flexDirection: 'row', alignItems: 'center', gap: 11 }, personName: { color: palette.ink, fontSize: 16, fontWeight: '900', flexShrink: 1 }, personEmail: { color: palette.muted, fontSize: 12, marginTop: 2 }, arrow: { color: palette.accent, fontSize: 26 }, statusLine: { flexDirection: 'row', flexWrap: 'wrap', gap: 6, borderTopWidth: 1, borderTopColor: palette.line, paddingTop: 12 },
  avatar: { width: 48, height: 48, borderRadius: 15, overflow: 'hidden', backgroundColor: palette.navy, alignItems: 'center', justifyContent: 'center' }, avatarSmall: { width: 38, height: 38, borderRadius: 12 }, avatarImage: { width: '100%', height: '100%', resizeMode: 'cover' }, avatarText: { color: 'white', fontWeight: '900', fontSize: 15 }, avatarTextSmall: { fontSize: 12 }, pill: { borderRadius: 999, paddingHorizontal: 9, paddingVertical: 5, alignSelf: 'flex-start' }, pillText: { fontSize: 10, fontWeight: '900' }, pillSuccess: { backgroundColor: palette.greenSoft }, pillSuccessText: { color: palette.green }, pillDanger: { backgroundColor: palette.redSoft }, pillDangerText: { color: palette.red }, pillNeutral: { backgroundColor: palette.accentSoft }, pillNeutralText: { color: palette.accent },
  windowCard: { backgroundColor: palette.navy }, smallCaps: { color: palette.accent, fontSize: 10, fontWeight: '900', letterSpacing: 1 }, windowTime: { color: 'white', fontSize: 24, fontWeight: '900', marginVertical: 5 }, classCard: { gap: 10 }, slotCount: { color: palette.muted, fontSize: 12, fontWeight: '800' }, slotRow: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', gap: 10, paddingTop: 11, borderTopWidth: 1, borderTopColor: palette.line }, slotTime: { color: palette.ink, fontWeight: '900' }, inlineActions: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 15 },
  laneCard: { flexDirection: 'row', alignItems: 'flex-start', gap: 12 }, laneNumber: { width: 34, height: 34, borderRadius: 11, backgroundColor: palette.navy, alignItems: 'center', justifyContent: 'center' }, laneNumberText: { color: 'white', fontWeight: '900' },
  liveCount: { minHeight: 122, backgroundColor: palette.navy, alignItems: 'center', justifyContent: 'center' }, liveNumber: { color: 'white', fontSize: 45, fontWeight: '900' }, liveLabel: { color: palette.muted, fontWeight: '800' }, liveDot: { position: 'absolute', top: 15, right: 15, width: 10, height: 10, borderRadius: 5, backgroundColor: '#12B76A' }, liveCar: { flexDirection: 'row', alignItems: 'center', gap: 12 }, warningCard: { borderColor: '#FDA29B', backgroundColor: palette.redSoft }, warningText: { color: palette.red, fontSize: 12, fontWeight: '800', marginTop: 5 },
  votePanel: { gap: 6, paddingTop: 8, borderTopWidth: 1, borderTopColor: palette.line },
  liveCarPhoto: { width: 88, height: 62, borderRadius: 10, overflow: 'hidden', backgroundColor: palette.surfaceRaised, alignItems: 'center', justifyContent: 'center' },
  liveCarPhotoImage: { width: '100%', height: '100%' },
  voteButtons: { flexDirection: 'row', gap: 8 },
  voteAction: { flex: 1, minHeight: 48, borderRadius: 12, borderWidth: 2, borderColor: 'transparent', flexDirection: 'row', gap: 6, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 10 },
  voteCount: { color: palette.ink, fontWeight: '900' },
  votePending: { opacity: 0.58 },
  historySummary: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12 }, historyCount: { color: palette.accent, fontSize: 18, fontWeight: '900' }, runCard: { gap: 8 },
  runHeader: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
  runHeading: { flex: 1, flexDirection: 'row', flexWrap: 'wrap', alignItems: 'baseline', columnGap: 9, rowGap: 2 },
  runNumber: { color: palette.ink, fontSize: 20, fontWeight: '900' },
  runTime: { color: palette.muted, fontSize: 11 },
  runFooter: { borderTopWidth: 1, borderTopColor: palette.line, paddingTop: 8 },
  voteLine: { flexDirection: 'row', gap: 14 }, voteUp: { color: palette.green, fontWeight: '900' }, voteDown: { color: palette.red, fontWeight: '900' }, replayIcon: { width: 44, height: 44, justifyContent: 'center', alignItems: 'center', borderRadius: 12, backgroundColor: palette.accentSoft }, videoStatus: { color: palette.muted, fontSize: 12, textTransform: 'capitalize' }, runDriver: { flexDirection: 'row', alignItems: 'center', gap: 10 }, driverName: { color: palette.ink, fontSize: 14, fontWeight: '900' }, driverCar: { color: palette.muted, fontSize: 12, marginTop: 1 },
  videoModal: { flex: 1, backgroundColor: '#0B1220', paddingTop: 64, paddingHorizontal: 18, paddingBottom: 34, gap: 22 }, videoTitle: { color: 'white', flex: 1, fontSize: 17, fontWeight: '900' }, video: { flex: 1, width: '100%', backgroundColor: 'black', borderRadius: 18 },
  chartCard: { gap: 16 }, barRow: { gap: 7 }, barLabel: { color: palette.ink, fontWeight: '800' }, barValue: { color: palette.accent, fontWeight: '900' }, barTrack: { height: 10, borderRadius: 99, overflow: 'hidden', backgroundColor: palette.surfaceRaised }, barFill: { height: '100%', borderRadius: 99, backgroundColor: palette.primary },
});
