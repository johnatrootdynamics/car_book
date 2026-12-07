import { useFocusEffect, useLocalSearchParams } from 'expo-router';
import { useCallback, useEffect, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { RentalInviteButton } from '@/components/RentalInviteButton';
import { Button, Card, Empty, Field, Loading, Screen, SectionTitle, ui } from '@/components/ui';
import { palette } from '@/lib/theme';
import type { TrackEvent } from '@/lib/types';
import { useAuth } from '@/providers/AuthProvider';

type Driver = { id: number; name: string; username: string };
type GuestList = {
  event: TrackEvent;
  invite_url: string | null;
  accepted: Driver[];
  pending: Driver[];
  choices: Driver[];
};

export default function RentalGuestsScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api } = useAuth();
  const [data, setData] = useState<GuestList | null>(null);
  const [query, setQuery] = useState('');
  const [choices, setChoices] = useState<Driver[]>([]);
  const [selected, setSelected] = useState<Driver[]>([]);
  const [searching, setSearching] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);
  const path = `/driver/private-rentals/events/${id}/guests`;
  const username = query.trim().replace(/^@+/, '');

  useFocusEffect(useCallback(() => {
    let active = true;
    api<GuestList>(path).then(result => {
      if (active) setData(result);
    }).catch(caught => {
      if (active) setError(caught instanceof Error ? caught.message : 'Couldn’t load the guest list.');
    });
    return () => { active = false; };
  }, [api, path, reload]));

  useEffect(() => {
    if (!username) return;
    let active = true;
    const timer = setTimeout(() => {
      api<GuestList>(`${path}?q=${encodeURIComponent(username)}`).then(result => {
        if (active) setChoices(result.choices);
      }).catch(caught => {
        if (active) setError(caught instanceof Error ? caught.message : 'Couldn’t search usernames.');
      }).finally(() => { if (active) setSearching(false); });
    }, 250);
    return () => { active = false; clearTimeout(timer); };
  }, [api, path, username]);

  function changeQuery(value: string) {
    if (value.trim().replace(/^@+/, '') !== username) {
      setChoices([]);
      setSearching(Boolean(value.trim().replace(/^@+/, '')));
      setError('');
    }
    setQuery(value);
  }

  function toggle(driver: Driver) {
    setSelected(current => current.some(item => item.id === driver.id)
      ? current.filter(item => item.id !== driver.id)
      : current.length < 25 ? [...current, driver] : current);
  }

  async function send() {
    if (busy || !selected.length) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const result = await api<{ sent: number }>(path, {
        method: 'POST', body: JSON.stringify({ driver_ids: selected.map(driver => driver.id) }),
      });
      setSelected([]);
      changeQuery('');
      setNotice(result.sent ? `Sent ${result.sent} invitation${result.sent === 1 ? '' : 's'}.` : 'Those drivers are already invited or registered.');
      setReload(value => value + 1);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Couldn’t send the invitations.');
    } finally {
      setBusy(false);
    }
  }

  if (!data && !error) return <Loading />;
  if (!data) return <Screen>
    <Empty title="Guest list unavailable" detail={error} />
    <Button title="Try again" onPress={() => { setError(''); setReload(value => value + 1); }} />
  </Screen>;

  const availability = data.event.availability?.driver;
  const canInvite = data.invite_url && !availability?.sold_out;
  return <Screen>
    <View style={styles.summary}>
      <Text accessibilityRole="header" style={ui.title}>{data.event.name}</Text>
      {availability && !availability.unlimited ? <Text style={ui.body}>{availability.sold} of {availability.capacity} driver spots taken, including yours</Text> : null}
    </View>
    {notice ? <Text accessibilityLiveRegion="polite" style={styles.notice}>{notice}</Text> : null}
    {error ? <Text accessibilityRole="alert" style={styles.error}>{error}</Text> : null}
    {canInvite ? <Card style={styles.section}>
      <SectionTitle title="Invite by username" />
      <Field value={query} onChangeText={changeQuery} accessibilityLabel="Search usernames" placeholder="@username" autoCapitalize="none" autoCorrect={false} maxLength={80} editable={!busy} />
      {searching ? <Text style={ui.body}>Searching…</Text> : null}
      {!searching && Boolean(username) && !choices.length ? <Text style={ui.body}>No matching drivers available to invite.</Text> : null}
      {choices.map(driver => {
        const checked = selected.some(item => item.id === driver.id);
        return <Pressable key={driver.id} accessibilityRole="checkbox" accessibilityState={{ checked }}
          disabled={busy || (!checked && selected.length >= 25)} onPress={() => toggle(driver)} style={styles.row}>
          <DriverLabel driver={driver} /><Text style={[styles.check, checked && styles.selected]}>{checked ? '✓' : '+'}</Text>
        </Pressable>;
      })}
      {selected.length ? <>
        <View style={styles.selectedDrivers}>{selected.map(driver => <Pressable key={driver.id} accessibilityRole="button"
          accessibilityLabel={`Remove @${driver.username} from selection`} disabled={busy} onPress={() => toggle(driver)} style={styles.chip}>
          <Text style={styles.notice}>@{driver.username} ×</Text>
        </Pressable>)}</View>
        <Button title={busy ? 'Sending…' : `Send ${selected.length} invitation${selected.length === 1 ? '' : 's'}`} disabled={busy} onPress={send} />
      </> : null}
    </Card> : null}
    <GuestSection title="Accepted" drivers={data.accepted} empty="No guests have accepted yet." />
    <GuestSection title="Pending" drivers={data.pending} empty="No pending username invitations." />
    {data.invite_url ? <RentalInviteButton url={data.invite_url} /> : null}
  </Screen>;
}

function DriverLabel({ driver }: { driver: Driver }) {
  return <View style={styles.driver}><Text style={styles.name}>{driver.name}</Text><Text style={ui.body}>@{driver.username}</Text></View>;
}

function GuestSection({ title, drivers, empty }: { title: string; drivers: Driver[]; empty: string }) {
  return <Card style={styles.section}>
    <SectionTitle title={`${title} (${drivers.length})`} />
    {drivers.length ? drivers.map(driver => <View key={driver.id} style={styles.row}><DriverLabel driver={driver} /></View>) : <Text style={ui.body}>{empty}</Text>}
  </Card>;
}

const styles = StyleSheet.create({
  summary: { gap: 4 },
  section: { gap: 8 },
  row: { minHeight: 48, paddingVertical: 6, flexDirection: 'row', alignItems: 'center', borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: palette.line },
  driver: { flex: 1, gap: 2 },
  name: { color: palette.ink, fontWeight: '800' },
  check: { paddingHorizontal: 10, paddingVertical: 5, color: palette.accent, fontWeight: '900' },
  selected: { borderRadius: 8, backgroundColor: palette.accentSoft },
  selectedDrivers: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  chip: { borderRadius: 8, padding: 8, backgroundColor: palette.accentSoft },
  notice: { color: palette.accent, fontWeight: '800' },
  error: { color: palette.red },
});
