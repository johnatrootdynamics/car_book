import { router, useFocusEffect, useLocalSearchParams } from 'expo-router';
import * as WebBrowser from 'expo-web-browser';
import { useCallback, useRef, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { Button, Card, Empty, Loading, Screen, SectionTitle, ui } from '@/components/ui';
import { eventDate, money, timeLabel } from '@/lib/format';
import { palette } from '@/lib/theme';
import type { Car, RentalSlot } from '@/lib/types';
import { useAuth } from '@/providers/AuthProvider';

type Booking = {
  id: number;
  slot_id: number;
  event_id: number | null;
  status: 'pending' | 'confirmed' | 'failed' | 'canceled' | 'expired';
  car: Car;
  amount: number;
  can_resume: boolean;
  failure_reason?: string | null;
  invite_url?: string | null;
};

type CheckoutDetails = {
  slot: RentalSlot;
  cars: Car[];
  payment_methods: { provider: string; label: string }[];
  booking: Booking | null;
};

type CheckoutResponse = { booking: Booking; checkout_url: string | null; return_url: string };

export default function PrivateRentalCheckoutScreen() {
  const { id, booking_id } = useLocalSearchParams<{ id: string; booking_id?: string }>();
  const slotId = Number(id);
  const callbackBookingId = Number(booking_id);
  const { account, api, loading: loadingAccount } = useAuth();
  const [checkout, setCheckout] = useState<CheckoutDetails | null>(null);
  const [booking, setBooking] = useState<Booking | null>(null);
  const [carId, setCarId] = useState<number>();
  const [provider, setProvider] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const action = useRef(false);
  const path = `/driver/private-rentals/slots/${slotId}`;
  const driver = account?.type === 'user';

  useFocusEffect(useCallback(() => {
    if (!driver || !Number.isSafeInteger(slotId) || slotId <= 0 || action.current) return;
    let active = true;
    setError('');
    async function load() {
      try {
        const details = await api<CheckoutDetails>(path);
        if (!active) return;
        setCheckout(details);
        setCarId(current => details.cars.some(car => car.id === current) ? current : details.cars[0]?.id);
        setProvider(current => details.payment_methods.some(method => method.provider === current) ? current : details.payment_methods[0]?.provider || '');
        setBooking(details.booking);
        if (callbackBookingId > 0 && details.booking?.id !== callbackBookingId && refresh === 0) {
          const result = await api<{ booking: Booking }>(`/driver/private-rentals/bookings/${callbackBookingId}`);
          if (active && result.booking.slot_id === slotId && !details.booking) setBooking(result.booking);
        }
      } catch (caught) {
        if (active) setError(caught instanceof Error ? caught.message : 'Unable to load the private rental.');
      }
    }
    void load();
    return () => { active = false; };
  }, [api, callbackBookingId, driver, path, refresh, slotId]));

  async function refreshBooking(bookingId: number) {
    const result = await api<{ booking: Booking }>(`/driver/private-rentals/bookings/${bookingId}`);
    if (result.booking.slot_id === slotId) setBooking(result.booking);
  }

  async function run(work: () => Promise<void>) {
    if (action.current) return;
    action.current = true;
    setBusy(true);
    setError('');
    try {
      await work();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'The rental checkout could not be completed.');
    } finally {
      action.current = false;
      setBusy(false);
    }
  }

  async function startCheckout() {
    if (!checkout) return;
    const result = await api<CheckoutResponse>(path, {
      method: 'POST',
      body: JSON.stringify({ car_id: carId, payment_method: provider, price_cents: Math.round(checkout.slot.price * 100) }),
    });
    setBooking(result.booking);
    if (result.checkout_url) {
      await WebBrowser.openAuthSessionAsync(result.checkout_url, result.return_url);
      await refreshBooking(result.booking.id);
    }
  }

  const reload = () => setRefresh(value => value + 1);
  if (loadingAccount) return <Loading />;
  if (!driver) return <Screen><Empty title="Driver account required" detail="Sign in to book a private day." /></Screen>;
  if (!Number.isSafeInteger(slotId) || slotId <= 0) return <Screen><Empty title="Rental unavailable" detail="Choose a time from the rental calendar." /></Screen>;
  if (!checkout && !error) return <Loading />;
  if (!checkout) return <Screen><Empty title="Couldn’t open this rental" detail={error} /><Button title="Try again" onPress={reload} /></Screen>;

  const { slot, cars, payment_methods: methods } = checkout;
  const amount = booking?.amount ?? slot.price;
  const displayPrice = amount === 0 ? 'Free' : money(amount);
  const activeHold = booking?.status === 'pending';
  const confirmed = booking?.status === 'confirmed' && booking.event_id;

  return <Screen>
    <Card style={styles.summary}>
      <Text accessibilityRole="header" style={styles.title}>{slot.name}</Text>
      <Text style={ui.body}>{slot.track.name} · {eventDate(slot.date)}</Text>
      <Text style={ui.body}>{timeLabel(slot.start_time)}–{timeLabel(slot.end_time)} · Up to {slot.driver_limit} {slot.driver_limit === 1 ? 'driver' : 'drivers'}</Text>
      <Text style={styles.price}>{displayPrice}</Text>
    </Card>
    {error ? <Text style={styles.error} accessibilityRole="alert">{error}</Text> : null}
    {confirmed ? <>
      <Card style={styles.success}><Text style={styles.successText}>Your private day is booked.</Text><Text style={ui.body}>{booking.car.label}</Text></Card>
      {booking.invite_url ? <Button title="Invite drivers" tone="secondary" onPress={() => router.push(`/private-rentals/guests/${booking.event_id}`)} /> : null}
      <Button title="View booked event" onPress={() => router.replace(`/event/${booking.event_id}`)} />
    </> : activeHold ? <>
      <Card style={styles.summary}>
        <Text style={ui.title}>Awaiting payment confirmation</Text>
        <Text style={ui.body}>{booking.car.label} · Your rental time is held temporarily.</Text>
      </Card>
      {booking.can_resume ? <Button title="Resume payment" disabled={busy} onPress={() => run(startCheckout)} /> : null}
      <Button title="Check payment status" tone="secondary" disabled={busy} onPress={() => run(() => refreshBooking(booking.id))} />
    </> : booking ? <>
      <Empty title={booking.status === 'expired' ? 'Rental hold expired' : 'Booking incomplete'} detail={booking.failure_reason || 'Refresh to see if this time is still available.'} />
      <Button title="Refresh availability" onPress={reload} />
    </> : <>
      <Text style={ui.body}>After you book, you can invite other drivers to join for free within your rental’s driver limit.</Text>
      <SectionTitle title="Primary vehicle" />
      {cars.length ? <Card style={styles.options}>{cars.map((car, index) => <Choice
        key={car.id} label={car.label} selected={carId === car.id} divided={index > 0} onPress={() => setCarId(car.id)}
      />)}</Card> : <>
        <Empty title="Add a vehicle to continue" detail="Choose the car you’ll bring to the track." />
        <Button title="Open garage" tone="secondary" onPress={() => router.push('/(tabs)/garage')} />
      </>}

      {amount > 0 && methods.length ? <>
        <SectionTitle title="Payment method" />
        <Card style={styles.options}>{methods.map((method, index) => <Choice
          key={method.provider} label={method.label} selected={provider === method.provider} divided={index > 0} onPress={() => setProvider(method.provider)}
        />)}</Card>
      </> : null}
      {cars.length > 0 && methods.length === 0 ? <Empty title="Online payment unavailable" detail="This track hasn’t set up payment for this rental." /> : null}
      {cars.length > 0 && methods.length > 0 ? <Button
        title={busy ? 'Preparing checkout…' : amount === 0 ? 'Book private day' : `Continue to payment · ${displayPrice}`}
        disabled={busy || !carId || !provider}
        onPress={() => run(startCheckout)}
      /> : null}
      {error ? <Button title="Refresh availability" tone="secondary" disabled={busy} onPress={reload} /> : null}
    </>}
  </Screen>;
}

function Choice({ label, selected, divided, onPress }: { label: string; selected: boolean; divided: boolean; onPress: () => void }) {
  return <Pressable accessibilityRole="radio" accessibilityState={{ checked: selected }} onPress={onPress}
    style={({ pressed }) => [styles.option, divided && styles.divider, pressed && styles.pressed]}>
    <Text style={styles.optionLabel}>{label}</Text>
    <View style={[styles.radio, selected && styles.radioSelected]} />
  </Pressable>;
}

const styles = StyleSheet.create({
  title: { color: palette.ink, fontSize: 21, fontWeight: '900' },
  summary: { gap: 5 },
  price: { color: palette.accent, fontWeight: '900', fontSize: 18, marginTop: 5 },
  options: { paddingVertical: 0 },
  option: { minHeight: 48, flexDirection: 'row', alignItems: 'center', gap: 10 },
  optionLabel: { flex: 1, color: palette.ink, fontWeight: '700' },
  divider: { borderTopColor: palette.line, borderTopWidth: StyleSheet.hairlineWidth },
  radio: { width: 18, height: 18, borderRadius: 9, borderWidth: 1, borderColor: palette.muted },
  radioSelected: { borderWidth: 5, borderColor: palette.accent },
  pressed: { opacity: .65 },
  error: { color: palette.red },
  success: { gap: 4, backgroundColor: palette.greenSoft },
  successText: { color: palette.green, fontWeight: '900', fontSize: 17 },
});
