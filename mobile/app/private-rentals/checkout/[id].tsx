import { router, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { type ReactNode, useCallback, useRef, useState } from 'react';
import { StyleSheet, Text } from 'react-native';

import { CheckoutCoupon, useCheckoutCoupon } from '@/components/CheckoutCoupon';
import { cartPrice, CheckoutCart, CheckoutFooter, CheckoutItem, CheckoutNotice, CheckoutPayment, CheckoutVehicle } from '@/components/CheckoutCart';
import { Button, Card, Empty, Loading, Screen, ui } from '@/components/ui';
import { timeLabel } from '@/lib/format';
import { openPaymentCheckout, supportsPayPalAppSwitch, type PaymentCheckout } from '@/lib/payment-checkout';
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

type CheckoutResponse = PaymentCheckout & { booking: Booking };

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
  const coupon = useCheckoutCoupon(api, path, {}, checkout?.slot.price ?? 0);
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
    if (!checkout || (!booking && !coupon.ready)) return;
    const result = await api<CheckoutResponse>(path, {
      method: 'POST',
      body: JSON.stringify({ car_id: carId, payment_method: provider, paypal_app_switch: supportsPayPalAppSwitch, ...coupon.checkoutFields, price_cents: Math.round(checkout.slot.price * 100) }),
    });
    setBooking(result.booking);
    if (result.checkout_url) {
      await openPaymentCheckout(result, account?.email);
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
  const amount = booking?.amount ?? coupon.total;
  const displayPrice = cartPrice(amount);
  const selectedCar = cars.find(car => car.id === carId);
  const selectedMethod = methods.find(method => method.provider === provider);
  const activeHold = booking?.status === 'pending';
  const eventId = booking?.status === 'confirmed' ? booking.event_id : null;
  let footer: ReactNode;
  if (eventId) {
    footer = <Button title="View booked event" onPress={() => router.replace(`/event/${eventId}`)} />;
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
      <Button title={payTitle} disabled={busy || !selectedCar || !coupon.ready || (amount > 0 && !selectedMethod)} onPress={() => run(startCheckout)} />
    </CheckoutFooter>;
  }

  return <CheckoutCart title={eventId ? 'Private day booked' : activeHold ? 'Payment pending' : 'Your cart'} footer={footer}>
      <CheckoutItem name={slot.name} track={slot.track} date={slot.date} price={cartPrice(booking?.amount ?? slot.price)}
        details={`${timeLabel(slot.start_time)}–${timeLabel(slot.end_time)} · Up to ${slot.driver_limit} ${slot.driver_limit === 1 ? 'driver' : 'drivers'}`} />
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
        {error ? <CheckoutNotice text={error} error /> : null}
        <Empty title={booking.status === 'expired' ? 'Rental hold expired' : 'Booking incomplete'} detail={booking.failure_reason || 'Refresh to see if this time is still available.'} />
        <Button title="Refresh availability" onPress={reload} />
      </> : <>
        <CheckoutVehicle cars={cars} selectedId={carId} onSelect={setCarId} busy={busy} onAdd={() => router.push('/(tabs)/garage')} />
        {slot.price > 0 ? <CheckoutCoupon coupon={coupon} disabled={busy} /> : null}
        {amount > 0 && methods.length ? <CheckoutPayment methods={methods} provider={provider} onSelect={setProvider} busy={busy} /> : null}
        {amount > 0 && cars.length > 0 && methods.length === 0 ? <Empty title="Online payment unavailable" detail="This track hasn’t set up payment for this rental." /> : null}
        {slot.driver_limit > 1 ? <CheckoutNotice text="You can invite other drivers at no extra charge after booking." /> : null}
        {error ? <Button title="Refresh availability" tone="secondary" disabled={busy} onPress={reload} /> : null}
      </>}
  </CheckoutCart>;
}

const styles = StyleSheet.create({
  status: { gap: 4 },
  itemTitle: { color: palette.ink, fontSize: 16, fontWeight: '800' },
  confirmation: { gap: 4, backgroundColor: palette.greenSoft },
  confirmedText: { color: palette.green, fontWeight: '800', fontSize: 16 },
});
