import { BarcodeScanningResult, CameraView, useCameraPermissions } from 'expo-camera';
import { router, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { useCallback, useEffect, useRef, useState } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from 'react-native';

import { NativeDateTimeField } from '@/components/planning';
import { Button, Card, Empty, Field, Screen, ui } from '@/components/ui';
import { eventDate, timeLabel } from '@/lib/format';
import { palette } from '@/lib/theme';
import { useAuth } from '@/providers/AuthProvider';

type GateEvent = { id: number; name: string; date: string; start_time?: string | null };
type GateEvents = { today: string; events: GateEvent[]; requested_event: GateEvent | null };
type Match = {
  code: string;
  kind: string;
  ticket_type: string;
  name: string;
  state: 'valid' | 'used' | 'unpaid';
  event: GateEvent;
  car?: { label: string };
  registration_id?: number;
  inspection_state?: 'not_started' | 'needs_attention' | 'passed';
};
type Notice = { tone: 'error' | 'success'; text: string };

function dateString(value: Date) {
  return [value.getFullYear(), value.getMonth() + 1, value.getDate()].map(part => String(part).padStart(2, '0')).join('-');
}

export default function ScannerScreen() {
  const { eventId } = useLocalSearchParams<{ eventId?: string }>();
  const { api } = useAuth();
  const [catalog, setCatalog] = useState<GateEvents>();
  const [selectedId, setSelectedId] = useState<number>();
  const [history, setHistory] = useState(false);
  const [historyEvent, setHistoryEvent] = useState<GateEvent>();
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  const [focused, setFocused] = useState(false);
  const lastRoute = useRef<string | undefined | null>(null);

  useFocusEffect(useCallback(() => {
    const controller = new AbortController();
    setFocused(true);
    setError('');
    const path = eventId ? `/staff/tickets/events?event_id=${encodeURIComponent(eventId)}` : '/staff/tickets/events';
    api<GateEvents>(path, { signal: controller.signal }).then(body => {
      if (controller.signal.aborted) return;
      setCatalog(body);
      if (lastRoute.current !== eventId) {
        lastRoute.current = eventId;
        const requested = body.requested_event;
        setSelectedId(requested?.date === body.today ? requested.id : undefined);
        const past = requested && requested.date < body.today ? requested : undefined;
        setHistoryEvent(past);
        setHistory(Boolean(past));
        if (requested && requested.date > body.today) setError('Check-in opens on the day of the event.');
      }
    }).catch(caught => {
      if (!controller.signal.aborted) setError(caught instanceof Error ? caught.message : 'Unable to load today’s events.');
    });
    return () => { controller.abort(); setFocused(false); };
  }, [api, eventId, retry]));

  const event = catalog?.events.find(option => option.id === selectedId);
  const changeMode = () => {
    setHistory(!history);
    setHistoryEvent(undefined);
    setError('');
  };

  return <Screen>
    <View style={styles.heading}>
      <Text accessibilityRole="header" style={styles.title}>{history ? 'Ticket history' : 'Ticket scanner'}</Text>
      <TextLink label={history ? 'Back to scanner' : 'Ticket history'} onPress={changeMode} />
    </View>
    {error ? <Text accessibilityRole="alert" style={styles.errorText}>{error}</Text> : null}
    {!catalog ? (error ? <Button tone="secondary" title="Retry" onPress={() => setRetry(value => value + 1)} /> : (
      <ActivityIndicator accessibilityLabel="Loading events" color={palette.accent} />
    )) : history ? <>
      {historyEvent ? <Card style={styles.scope}>
        <View style={styles.scopeCopy}><Text style={ui.title}>{historyEvent.name}</Text><Text style={ui.body}>{eventDate(historyEvent.date)}</Text></View>
        <TextLink label="All past events" onPress={() => setHistoryEvent(undefined)} />
      </Card> : null}
      <TicketSearch key={`history-${historyEvent?.id ?? 'all'}`} event={historyEvent} history today={catalog.today} active={focused} />
    </> : event ? <>
      <Card style={styles.scope}>
        <View style={styles.scopeCopy}><Text style={ui.title}>{event.name}</Text><Text style={ui.body}>{eventDate(event.date)}{event.start_time ? ` · ${timeLabel(event.start_time)}` : ''}</Text></View>
        <TextLink label="Switch event" onPress={() => setSelectedId(undefined)} />
      </Card>
      <TicketSearch key={`gate-${event.id}`} event={event} today={catalog.today} active={focused} />
    </> : catalog.events.length ? <Card>
      <Text style={ui.title}>Today's events</Text>
      {catalog.events.map(option => <Pressable key={option.id} accessibilityRole="button" onPress={() => { setError(''); setSelectedId(option.id); }} style={styles.eventOption}>
        <Text style={styles.eventName}>{option.name}</Text>
        <Text style={ui.body}>{option.start_time ? timeLabel(option.start_time) : 'Open scanner'} ›</Text>
      </Pressable>)}
    </Card> : <Empty title="No events today" detail={eventDate(catalog.today)} />}
  </Screen>;
}

function TextLink({ label, onPress }: { label: string; onPress: () => void }) {
  return <Pressable accessibilityRole="button" onPress={onPress} hitSlop={8}>
    <Text style={styles.link}>{label}</Text>
  </Pressable>;
}

function TicketSearch({ event, history = false, today, active }: { event?: GateEvent; history?: boolean; today: string; active: boolean }) {
  const { api } = useAuth();
  const [permission, askPermission] = useCameraPermissions();
  const [query, setQuery] = useState('');
  const [date, setDate] = useState<Date | null>(null);
  const [matches, setMatches] = useState<Match[]>([]);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice>();
  const inFlight = useRef<AbortController | null>(null);
  const lastCode = useRef('');

  useEffect(() => () => inFlight.current?.abort(), []);

  async function lookup(value: string) {
    if (!value.trim() || inFlight.current) return;
    const controller = new AbortController();
    inFlight.current = controller;
    setBusy(true);
    setNotice(undefined);
    setMatches([]);
    try {
      const result = await api<{ results: Match[] }>(history ? '/staff/tickets/history' : '/staff/tickets/lookup', {
        method: 'POST', signal: controller.signal,
        body: JSON.stringify({ query: value, event_id: event?.id, date: date ? dateString(date) : undefined }),
      });
      if (controller.signal.aborted) return;
      setMatches(result.results);
      if (!result.results.length) setNotice({ tone: 'error', text: history ? 'No matching past tickets.' : 'No matching tickets for this event.' });
    } catch (caught) {
      if (!controller.signal.aborted) setNotice({ tone: 'error', text: caught instanceof Error ? caught.message : 'Lookup failed.' });
    } finally {
      if (inFlight.current === controller) inFlight.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  async function admit(match: Match) {
    if (history || !event || inFlight.current) return;
    const controller = new AbortController();
    inFlight.current = controller;
    setBusy(true);
    setNotice(undefined);
    try {
      const result = await api<{ ticket: Match }>(`/staff/tickets/${encodeURIComponent(match.code)}/check-in`, {
        method: 'POST', signal: controller.signal, body: JSON.stringify({ event_id: event.id }),
      });
      if (controller.signal.aborted) return;
      setMatches([result.ticket]);
      setNotice({ tone: 'success', text: `${result.ticket.name} is checked in.` });
    } catch (caught) {
      if (!controller.signal.aborted) setNotice({ tone: 'error', text: caught instanceof Error ? caught.message : 'Check-in failed.' });
    } finally {
      if (inFlight.current === controller) inFlight.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  function scan({ data }: BarcodeScanningResult) {
    if (inFlight.current || data === lastCode.current) return;
    lastCode.current = data;
    setQuery(data);
    void lookup(data);
  }

  function clear() {
    lastCode.current = '';
    setQuery('');
    setMatches([]);
    setNotice(undefined);
  }

  const holdingTicket = matches.some(match => match.state === 'valid');
  const yesterday = new Date(`${today}T12:00:00`);
  yesterday.setDate(yesterday.getDate() - 1);

  return <>
    {history && !event ? <NativeDateTimeField label="Event date" mode="date" value={date} optional maximumDate={yesterday}
      onChange={nextDate => {
        inFlight.current?.abort();
        inFlight.current = null;
        setBusy(false);
        setDate(nextDate && dateString(nextDate) > dateString(yesterday) ? yesterday : nextDate);
        setMatches([]);
        setNotice(undefined);
      }} /> : null}
    {!history ? (!permission?.granted ? <Card style={styles.cameraPermission}>
      <Text style={ui.body}>Allow camera access to scan tickets.</Text>
      <Button title="Allow camera" tone="secondary" onPress={askPermission} />
    </Card> : active ? <View style={styles.cameraWrap}>
      <CameraView style={styles.camera} facing="back" barcodeScannerSettings={{ barcodeTypes: ['qr'] }} onBarcodeScanned={busy || holdingTicket ? undefined : scan} />
      <View pointerEvents="none" style={styles.frame} />
      <View style={styles.cameraLabel}><Text style={styles.cameraLabelText}>{holdingTicket ? 'Ticket ready for review' : 'Hold QR inside the frame'}</Text></View>
    </View> : null) : null}
    <View style={styles.search}>
      <Field style={styles.searchField} accessibilityLabel="Name, email, or ticket code" autoCapitalize="none"
        placeholder="Name, email, or ticket code" value={query} onChangeText={setQuery} onSubmitEditing={() => void lookup(query)} />
      <Button title="Find" onPress={() => void lookup(query)} disabled={busy || !query.trim()} />
    </View>
    {busy ? <ActivityIndicator accessibilityLabel="Loading ticket" color={palette.accent} /> : null}
    {notice ? <View style={[styles.notice, notice.tone === 'success' ? styles.success : styles.error]}>
      <Text accessibilityRole={notice.tone === 'error' ? 'alert' : undefined} accessibilityLiveRegion="polite"
        style={notice.tone === 'success' ? styles.successText : styles.errorText}>{notice.text}</Text>
    </View> : null}
    {matches.map(match => <TicketResult key={match.code} match={match} history={history} busy={busy} onAdmit={() => void admit(match)} />)}
    {!history && holdingTicket ? <Button title="Scan next ticket" tone="secondary" onPress={clear} disabled={busy} /> : null}
  </>;
}

function TicketResult({ match, history, busy, onAdmit }: { match: Match; history: boolean; busy: boolean; onAdmit: () => void }) {
  const checkedIn = match.state === 'used';
  const stop = checkedIn && !history && match.kind !== 'driver';
  const status = checkedIn ? (stop ? 'STOP · USED' : '✓ CHECKED IN')
    : match.state === 'valid' ? (history ? 'CONFIRMED' : 'READY') : 'UNPAID';

  return <Card style={stop ? styles.usedCard : undefined}>
    <View style={styles.resultHeading}>
      <View style={styles.scopeCopy}>
        <Text style={styles.kind}>{match.ticket_type}</Text>
        <Text style={styles.person}>{match.name}</Text>
      </View>
      <View style={[styles.state, stop || match.state === 'unpaid' ? styles.stateStop : styles.stateValid]}>
        <Text style={[styles.stateText, stop || match.state === 'unpaid' ? styles.stateStopText : styles.successText]}>{status}</Text>
      </View>
    </View>
    {history ? <Text style={ui.body}>{match.event.name} · {eventDate(match.event.date)} · {match.code}</Text> : null}
    {match.car ? <Text style={ui.body}>{match.car.label}</Text> : null}
    {!history && match.state === 'valid' ? <Button title="Check in" onPress={onAdmit} disabled={busy} /> : null}
    {!history && checkedIn && match.kind === 'driver' && match.registration_id ? (
      <Button title={match.inspection_state === 'passed' ? 'Review inspection' : 'Inspect vehicle'}
        onPress={() => router.push(`/inspection/${match.registration_id}`)} disabled={busy} />
    ) : null}
  </Card>;
}

const styles = StyleSheet.create({
  heading: { flexDirection: 'row', alignItems: 'baseline', justifyContent: 'space-between', gap: 12 },
  title: { color: palette.ink, fontSize: 25, fontWeight: '900', flexShrink: 1 },
  link: { color: palette.accent, fontWeight: '800', fontSize: 13 },
  scope: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  scopeCopy: { flex: 1, gap: 3 },
  eventOption: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', gap: 12, paddingVertical: 13, marginTop: 4, borderTopWidth: 1, borderTopColor: palette.line },
  eventName: { flex: 1, color: palette.ink, fontWeight: '800' },
  cameraPermission: { gap: 8 },
  cameraWrap: { height: 285, borderRadius: 12, overflow: 'hidden', backgroundColor: '#000' },
  camera: { flex: 1 },
  frame: { position: 'absolute', width: 190, height: 190, borderWidth: 2, borderColor: 'white', borderRadius: 16, alignSelf: 'center', top: 34 },
  cameraLabel: { position: 'absolute', bottom: 14, alignSelf: 'center', backgroundColor: 'rgba(16,24,40,.84)', paddingHorizontal: 13, paddingVertical: 8, borderRadius: 16 },
  cameraLabelText: { color: 'white', fontSize: 12, fontWeight: '800' },
  search: { flexDirection: 'row', gap: 8 },
  searchField: { flex: 1 },
  notice: { borderRadius: 8, padding: 12 },
  success: { backgroundColor: palette.greenSoft },
  error: { backgroundColor: palette.redSoft },
  successText: { color: palette.green, fontWeight: '800' },
  errorText: { color: palette.red, fontWeight: '800' },
  resultHeading: { flexDirection: 'row', alignItems: 'center', gap: 10, marginBottom: 8 },
  kind: { color: palette.accent, fontSize: 11, fontWeight: '800', textTransform: 'uppercase' },
  person: { color: palette.ink, fontSize: 18, fontWeight: '900' },
  state: { borderRadius: 14, paddingHorizontal: 9, paddingVertical: 5 },
  stateText: { fontSize: 11, fontWeight: '900' },
  stateValid: { backgroundColor: palette.greenSoft },
  stateStop: { backgroundColor: palette.dangerFill },
  stateStopText: { color: 'white' },
  usedCard: { borderColor: palette.red, borderWidth: 2 },
});
