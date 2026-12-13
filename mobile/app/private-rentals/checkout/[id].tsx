import { router, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { SymbolView } from 'expo-symbols';
import * as WebBrowser from 'expo-web-browser';
import { type ReactNode, useCallback, useRef, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { TrackLogo } from '@/components/TrackLogo';
import { Button, Card, Empty, Loading, Screen, ui } from '@/components/ui';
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
  const [choosingCar, setChoosingCar] = useState(false);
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
  const selectedCar = cars.find(car => car.id === carId);
  const selectedMethod = methods.find(method => method.provider === provider);
  const activeHold = booking?.status === 'pending';
  const eventId = booking?.status === 'confirmed' ? booking.event_id : null;
  let footer: ReactNode;
  if (eventId) {
    footer = <View style={styles.column}>
      <Button title="View booked event" onPress={() => router.replace(`/event/${eventId}`)} />
    </View>;
  } else if (activeHold) {
    footer = <CheckoutFooter total={displayPrice} error={error}>
      <Button
        title={busy ? 'Checking payment…' : booking.can_resume ? 'Resume payment' : 'Check payment status'}
        disabled={busy}
        onPress={() => run(booking.can_resume ? startCheckout : () => refreshBooking(booking.id))}
      />
    </CheckoutFooter>;
  } else if (!booking) {
    let payTitle = 'Continue to payment';
    if (busy) payTitle = 'Preparing checkout…';
    else if (amount === 0) payTitle = 'Book private day';
    else if (selectedMethod?.provider === 'paypal') payTitle = 'Pay with PayPal';
    footer = <CheckoutFooter total={displayPrice} error={error}>
      <Button title={payTitle} disabled={busy || !selectedCar || !selectedMethod} onPress={() => run(startCheckout)} />
    </CheckoutFooter>;
  }

  return <Screen footer={footer}>
    <View style={[styles.column, styles.content]}>
      <Text accessibilityRole="header" style={styles.title}>{eventId ? 'Private day booked' : activeHold ? 'Payment pending' : 'Your cart'}</Text>
      <Card style={styles.item}>
        <View style={styles.itemHeader}>
          <TrackLogo url={slot.track.logo_url} size={48} />
          <View style={styles.copy}>
            <Text style={styles.itemTitle}>{slot.name}</Text>
            <Text style={styles.detail}>{slot.track.name}</Text>
          </View>
          <Text style={styles.itemPrice}>{displayPrice}</Text>
        </View>
        <View style={styles.itemDetails}>
          <Text style={styles.detail}>{eventDate(slot.date)}</Text>
          <Text style={styles.detail}>{timeLabel(slot.start_time)}–{timeLabel(slot.end_time)} · Up to {slot.driver_limit} {slot.driver_limit === 1 ? 'driver' : 'drivers'}</Text>
        </View>
      </Card>
      {eventId ? <>
        <Card style={styles.confirmation}>
          <Text style={styles.confirmedText}>Your track time is reserved.</Text>
          <Text style={ui.body}>{booking?.car.label}</Text>
        </Card>
        {booking?.invite_url ? <Button title="Invite drivers" tone="secondary" onPress={() => router.push(`/private-rentals/guests/${eventId}`)} /> : null}
      </> : activeHold ? <>
        <Card style={styles.status}>
          <Text style={styles.itemTitle}>{booking.car.label}</Text>
          <Text style={ui.body}>Your rental time is held while payment is confirmed.</Text>
        </Card>
        {booking.can_resume ? <Button title="Check payment status" tone="secondary" disabled={busy} onPress={() => run(() => refreshBooking(booking.id))} /> : null}
      </> : booking ? <>
        {error ? <Text style={styles.error} accessibilityRole="alert">{error}</Text> : null}
        <Empty title={booking.status === 'expired' ? 'Rental hold expired' : 'Booking incomplete'} detail={booking.failure_reason || 'Refresh to see if this time is still available.'} />
        <Button title="Refresh availability" onPress={reload} />
      </> : <>
        <View style={styles.section}>
          <Text accessibilityRole="header" style={styles.sectionTitle}>Primary vehicle</Text>
          <Card style={styles.options}>
            <View style={styles.option}>
              <View style={styles.carMark}>
                <SymbolView name={{ ios: 'car.side.fill', android: 'directions_car', web: 'directions_car' }} size={19} tintColor={palette.accent} accessible={false} />
              </View>
              <Text style={styles.optionLabel}>{selectedCar?.label || 'Add a vehicle to continue'}</Text>
              {!cars.length || cars.length > 1 ? <Pressable
                accessibilityRole="button"
                accessibilityLabel={cars.length ? 'Change vehicle' : 'Open garage'}
                accessibilityState={cars.length ? { expanded: choosingCar, disabled: busy } : undefined}
                disabled={busy}
                onPress={() => cars.length ? setChoosingCar(open => !open) : router.push('/(tabs)/garage')}
                style={({ pressed }) => [styles.change, pressed && styles.pressed]}
              >
                <Text style={styles.actionText}>{cars.length ? (choosingCar ? 'Done' : 'Change') : 'Garage'}</Text>
              </Pressable> : null}
            </View>
            {choosingCar && cars.length > 1 ? cars.map(car => <Choice
              key={car.id} label={car.label} selected={carId === car.id} divided disabled={busy}
              onPress={() => { setCarId(car.id); setChoosingCar(false); }}
            />) : null}
          </Card>
        </View>
        {amount > 0 && methods.length ? <View style={styles.section}>
          <Text accessibilityRole="header" style={styles.sectionTitle}>Payment</Text>
          <Card style={styles.options}>{methods.map((method, index) => <Choice
            key={method.provider} label={method.label} mark={<ProviderMark provider={method.provider} />}
            selected={provider === method.provider} divided={index > 0} disabled={busy} onPress={() => setProvider(method.provider)}
          />)}</Card>
        </View> : null}
        {cars.length > 0 && methods.length === 0 ? <Empty title="Online payment unavailable" detail="This track hasn’t set up payment for this rental." /> : null}
        {slot.driver_limit > 1 ? <Text style={styles.note}>You can invite other drivers at no extra charge after booking.</Text> : null}
        {error ? <Button title="Refresh availability" tone="secondary" disabled={busy} onPress={reload} /> : null}
      </>}
    </View>
  </Screen>;
}

function CheckoutFooter({ total, error, children }: { total: string; error: string; children: ReactNode }) {
  return <View style={[styles.column, styles.footerContent]}>
    {error ? <Text style={styles.error} accessibilityRole="alert">{error}</Text> : null}
    <View style={styles.checkoutBar}>
      <View style={styles.totalBlock}>
        <Text style={styles.detail}>Total</Text>
        <Text style={styles.total}>{total}</Text>
      </View>
      <View style={styles.checkoutAction}>{children}</View>
    </View>
  </View>;
}

function Choice({ label, mark, selected, divided, disabled, onPress }: {
  label: string; mark?: ReactNode; selected: boolean; divided: boolean; disabled: boolean; onPress: () => void;
}) {
  return <Pressable accessibilityRole="radio" accessibilityState={{ checked: selected, disabled }} disabled={disabled} onPress={onPress}
    style={({ pressed }) => [styles.option, divided && styles.divider, selected && styles.optionSelected, pressed && styles.pressed]}>
    {mark}
    <Text style={styles.optionLabel}>{label}</Text>
    <View style={[styles.radio, selected && styles.radioSelected]}>{selected ? <View style={styles.radioDot} /> : null}</View>
  </Pressable>;
}

function ProviderMark({ provider }: { provider: string }) {
  if (provider === 'paypal' || provider === 'stripe') return <View style={[styles.providerMark, provider === 'paypal' ? styles.paypal : styles.stripe]}>
    <Text accessible={false} style={styles.providerLetter}>{provider === 'paypal' ? 'P' : 'S'}</Text>
  </View>;
  return <View style={styles.carMark}>
    <SymbolView name={{ ios: 'creditcard', android: 'credit_card', web: 'credit_card' }} size={18} tintColor={palette.accent} accessible={false} />
  </View>;
}

const styles = StyleSheet.create({
  column: { alignSelf: 'center', width: '100%', maxWidth: 580 },
  content: { gap: 18 },
  title: { color: palette.ink, fontSize: 26, fontWeight: '900' },
  item: { gap: 12, borderRadius: 12 },
  itemHeader: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 10 },
  copy: { flex: 1, minWidth: 100, gap: 3 },
  itemTitle: { color: palette.ink, fontSize: 16, fontWeight: '800' },
  itemPrice: { color: palette.ink, fontSize: 16, fontWeight: '800', fontVariant: ['tabular-nums'] },
  itemDetails: { gap: 4, paddingTop: 10, borderTopColor: palette.line, borderTopWidth: StyleSheet.hairlineWidth },
  detail: { color: palette.muted, fontSize: 13 },
  section: { gap: 7 },
  sectionTitle: { color: palette.ink, fontSize: 15, fontWeight: '800' },
  options: { padding: 0, overflow: 'hidden', borderRadius: 10 },
  option: { minHeight: 56, paddingHorizontal: 12, paddingVertical: 7, flexDirection: 'row', alignItems: 'center', gap: 10 },
  optionSelected: { backgroundColor: palette.accentSoft },
  optionLabel: { flex: 1, color: palette.ink, fontSize: 14, fontWeight: '700' },
  carMark: { width: 34, height: 34, borderRadius: 8, backgroundColor: palette.navy, alignItems: 'center', justifyContent: 'center' },
  providerMark: { width: 34, height: 34, borderRadius: 8, alignItems: 'center', justifyContent: 'center' },
  paypal: { backgroundColor: '#003087' },
  stripe: { backgroundColor: '#5148DF' },
  providerLetter: { color: 'white', fontSize: 18, fontWeight: '900' },
  change: { minHeight: 44, justifyContent: 'center', paddingHorizontal: 4 },
  actionText: { color: palette.accent, fontSize: 13, fontWeight: '800' },
  divider: { borderTopColor: palette.line, borderTopWidth: StyleSheet.hairlineWidth },
  radio: { width: 20, height: 20, borderRadius: 10, borderWidth: 1, borderColor: palette.muted, alignItems: 'center', justifyContent: 'center' },
  radioSelected: { borderColor: palette.accent },
  radioDot: { width: 10, height: 10, borderRadius: 5, backgroundColor: palette.accent },
  pressed: { opacity: .65 },
  note: { color: palette.muted, fontSize: 12, lineHeight: 17 },
  footerContent: { gap: 8 },
  checkoutBar: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 14 },
  totalBlock: { gap: 2 },
  total: { color: palette.ink, fontSize: 22, fontWeight: '900', fontVariant: ['tabular-nums'] },
  checkoutAction: { flex: 1, minWidth: 140 },
  error: { color: palette.red, fontSize: 13, lineHeight: 18 },
  status: { gap: 4 },
  confirmation: { gap: 4, backgroundColor: palette.greenSoft },
  confirmedText: { color: palette.green, fontWeight: '800', fontSize: 16 },
});
