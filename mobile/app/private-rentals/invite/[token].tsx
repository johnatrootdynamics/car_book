import { Redirect, router, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { useCallback, useRef, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { Button, Card, Empty, Loading, Screen, SectionTitle, ui } from '@/components/ui';
import { eventDate, timeLabel } from '@/lib/format';
import { palette } from '@/lib/theme';
import type { Car, TrackEvent } from '@/lib/types';
import { useAuth } from '@/providers/AuthProvider';

type Invitation = { event: TrackEvent; cars: Car[]; registered: boolean };

export default function PrivateRentalInviteScreen() {
  const { token, source } = useLocalSearchParams<{ token: string; source?: string }>();
  const { account, api, loading, signOut } = useAuth();
  const [invitation, setInvitation] = useState<Invitation | null>(null);
  const [carId, setCarId] = useState<number>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const path = `/driver/private-rentals/${source === 'account' ? 'invitations' : 'invites'}/${encodeURIComponent(token)}`;

  useFocusEffect(useCallback(() => {
    if (account?.type !== 'user' || account.must_change_password) return;
    let active = true;
    api<Invitation>(path).then(result => {
      if (!active) return;
      setInvitation(result);
      setCarId(previous => result.cars.some(car => car.id === previous) ? previous : result.cars[0]?.id);
      setError('');
    }).catch(caught => {
      if (active) setError(caught instanceof Error ? caught.message : 'Try opening the invitation again.');
    });
    return () => { active = false; };
  }, [account, api, path]));

  async function join() {
    if (pending.current || !carId) return;
    pending.current = true;
    setBusy(true);
    setError('');
    try {
      const result = await api<{ event_id: number }>(path, { method: 'POST', body: JSON.stringify({ car_id: carId }) });
      router.replace(`/event/${result.event_id}`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Couldn’t join this private day.');
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  const params = { rentalInvite: token, rentalInviteSource: source };
  const login = { pathname: '/login' as const, params };
  if (loading) return <Loading />;
  if (!account) return <Redirect href={login} />;
  if (account.type !== 'user') return <Screen>
    <Empty title="Driver account required" detail="Sign in as a driver to use this invitation." />
    <Button title="Switch accounts" onPress={async () => { await signOut(); router.replace(login); }} />
  </Screen>;
  if (account.must_change_password) return <Redirect href={{ pathname: '/change-password', params }} />;
  if (!invitation && !error) return <Loading />;
  if (!invitation) return <Screen><Empty title="Invitation unavailable" detail={error} /></Screen>;

  const { event, cars, registered } = invitation;
  const driverAvailability = event.availability?.driver;
  const full = driverAvailability?.sold_out;
  return <Screen>
    <Card style={styles.summary}>
      <Text accessibilityRole="header" style={ui.title}>{event.name}</Text>
      <Text style={ui.body}>{event.track.name} · {eventDate(event.date)}</Text>
      {event.start_time && event.end_time ? <Text style={ui.body}>{timeLabel(event.start_time)}–{timeLabel(event.end_time)}</Text> : null}
      <Text style={styles.included}>Driver entry included</Text>
    </Card>
    {error ? <Text style={styles.error} accessibilityRole="alert">{error}</Text> : null}
    {registered ? <Button title="View your private day" onPress={() => router.replace(`/event/${event.id}`)} />
      : full ? <Empty title="Driver limit reached" detail="All driver spots for this private day are taken." />
      : cars.length ? <>
        <SectionTitle title="Choose your vehicle" />
        <Card style={styles.cars}>
          {cars.map((car, index) => <Pressable key={car.id} disabled={busy} accessibilityRole="radio" accessibilityState={{ checked: car.id === carId }}
            onPress={() => setCarId(car.id)} style={[styles.car, index > 0 && styles.divider]}>
            <Text style={styles.name}>{car.label}</Text>
            <View style={[styles.radio, car.id === carId && styles.selected]} />
          </Pressable>)}
        </Card>
        <Button title={busy ? 'Joining…' : 'Join private day'} disabled={busy || !carId} onPress={join} />
      </> : <>
        <Empty title="Add a vehicle" detail="Choose the car you’ll bring to the private day." />
        <Button title="Add a vehicle" onPress={() => router.push('/car/new')} />
      </>}
  </Screen>;
}

const styles = StyleSheet.create({
  summary: { gap: 5 },
  included: { color: palette.green, fontWeight: '800', marginTop: 4 },
  error: { color: palette.red },
  cars: { paddingVertical: 0 },
  car: { minHeight: 48, flexDirection: 'row', alignItems: 'center', gap: 10 },
  name: { flex: 1, color: palette.ink, fontWeight: '700' },
  divider: { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: palette.line },
  radio: { width: 18, height: 18, borderRadius: 9, borderWidth: 1, borderColor: palette.muted },
  selected: { borderWidth: 5, borderColor: palette.accent },
});
