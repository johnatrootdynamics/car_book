import { router, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { SymbolView } from 'expo-symbols';
import { useCallback, useEffect, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { CheckoutCoupon, useCheckoutCoupon } from '@/components/CheckoutCoupon';
import { cartPrice, CheckoutCart, CheckoutFooter, CheckoutItem, CheckoutNotice, CheckoutPayment, CheckoutVehicle } from '@/components/CheckoutCart';
import { Button, Card, Empty, Hero, Loading, Screen } from '@/components/ui';
import { timeLabel } from '@/lib/format';
import { openPaymentCheckout, supportsPayPalAppSwitch, type PaymentCheckout } from '@/lib/payment-checkout';
import { palette } from '@/lib/theme';
import type { Car, TrackEvent } from '@/lib/types';
import { useAuth } from '@/providers/AuthProvider';

type PaymentMethod = { provider: string; label: string };
type CheckoutData = {
  event: TrackEvent;
  cars: Car[];
  payment_methods: PaymentMethod[];
  buyer: { name: string; email: string };
};
type Order = {
  id: number;
  event_id: number;
  amount: number;
  payment_method: string;
  payment_mode: string;
  payment_status: string;
  failure_reason?: string | null;
};
type CheckoutResponse = PaymentCheckout & {
  order: Order;
  completed: boolean;
};

export default function DriverCheckoutScreen() {
  const params = useLocalSearchParams<{ id: string; checkout_status?: string; order_id?: string }>();
  const eventId = Number(params.id);
  const { account, api } = useAuth();
  const [data, setData] = useState<CheckoutData | null>(null);
  const [carId, setCarId] = useState<number | null>(null);
  const [provider, setProvider] = useState('');
  const [order, setOrder] = useState<Order | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const path = `/driver/events/${eventId}/checkout`;
  const coupon = useCheckoutCoupon(api, path, {}, data?.event.prices.driver ?? 0);

  const load = useCallback(async () => {
    if (account?.type !== 'user' || !eventId) return;
    setLoading(true); setError('');
    try {
      const body = await api<CheckoutData>(`/driver/events/${eventId}/checkout`);
      setData(body);
      setCarId(current => current && body.cars.some(car => car.id === current) ? current : body.cars[0]?.id || null);
      setProvider(current => current && body.payment_methods.some(method => method.provider === current) ? current : body.payment_methods[0]?.provider || '');
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Unable to prepare checkout.');
    } finally { setLoading(false); }
  }, [account, api, eventId]);

  const refreshOrder = useCallback(async (orderId: number) => {
    const body = await api<{ order: Order }>(`/driver/orders/${orderId}`);
    setOrder(body.order);
    if (body.order.payment_status === 'paid') {
      setNotice('Payment confirmed. Your driver ticket and QR code are ready.');
      setError('');
    } else if (body.order.payment_status === 'failed') {
      setError(body.order.failure_reason || 'The payment could not be completed.');
    } else if (body.order.payment_status === 'canceled') {
      setNotice('Checkout was canceled. You can start again when ready.');
    } else {
      setNotice('Payment is still processing. Your ticket will appear as soon as it is confirmed.');
    }
    return body.order;
  }, [api]);

  useFocusEffect(useCallback(() => { load(); }, [load]));
  useEffect(() => {
    const returnedOrderId = Number(params.order_id || 0);
    if (!returnedOrderId) return;
    refreshOrder(returnedOrderId).catch(caught => setError(caught instanceof Error ? caught.message : 'Unable to check payment status.'));
  }, [params.checkout_status, params.order_id, refreshOrder]);

  const purchase = async () => {
    if (!carId || !coupon.ready || (coupon.total > 0 && !provider)) return;
    setBusy(true); setError(''); setNotice('');
    try {
      const result = await api<CheckoutResponse>(path, {
        method: 'POST',
        body: JSON.stringify({ car_id: carId, payment_method: provider, paypal_app_switch: supportsPayPalAppSwitch, ...coupon.checkoutFields }),
      });
      setOrder(result.order);
      if (result.completed) {
        setNotice('Your driver ticket and QR code are ready.');
        return;
      }
      const outcome = await openPaymentCheckout(result, account?.email);
      if (outcome === 'success') {
        await refreshOrder(result.order.id);
      } else {
        setNotice('No payment was completed. You can resume checkout when ready.');
      }
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Unable to start checkout.');
    } finally { setBusy(false); }
  };

  if (account?.type !== 'user') return <Screen><Empty title="Driver account required" detail="Sign in as a driver to purchase admission." /></Screen>;
  if (loading && !data && !order) return <Loading />;
  if (order?.payment_status === 'paid') return <Screen>
    <Hero eyebrow="Payment confirmed" title="You’re going racing" subtitle="Your registration is complete and the ticket QR code is ready in the app." />
    <Card style={styles.successCard}><View style={styles.successIcon}><SymbolView name={{ ios: 'checkmark', android: 'checkmark', web: 'checkmark' } as any} tintColor="white" size={28} /></View><Text style={styles.successTitle}>Driver ticket confirmed</Text><Text style={styles.centerCopy}>We also sent the ticket to your email. Bring the QR code to check-in and inspection.</Text></Card>
    <Button title="View ticket for this event" onPress={() => router.replace({ pathname: '/(tabs)/tickets', params: { eventId: String(eventId) } })} />
    <Button tone="secondary" title="Back to event" onPress={() => router.replace(`/event/${eventId}`)} />
  </Screen>;
  if (!data) return <Screen><BackButton eventId={eventId} /><Empty title="Checkout unavailable" detail={error || 'Try again in a moment.'} /><Button title="Try again" onPress={load} /></Screen>;

  const { event, cars, payment_methods: methods } = data;
  const amount = coupon.total;
  const price = cartPrice(amount);
  const remaining = event.availability?.driver;
  const start = event.start_time ? timeLabel(event.start_time) : '';
  const end = start && event.end_time ? timeLabel(event.end_time) : '';
  const details = ['Driver admission', end ? `${start}–${end}` : start].filter(Boolean).join(' · ');
  const payTitle = busy ? 'Preparing checkout…' : amount === 0 ? 'Confirm driver ticket' : provider === 'paypal' ? 'Pay with PayPal' : 'Continue to payment';

  return <CheckoutCart footer={<CheckoutFooter total={price} error={error}>
    <Button title={payTitle} onPress={purchase} disabled={busy || !carId || !coupon.ready || (amount > 0 && !provider) || remaining?.sold_out} />
  </CheckoutFooter>}>
    {!router.canGoBack() ? <BackButton eventId={eventId} /> : null}
    <CheckoutItem name={event.name} track={event.track} date={event.date} details={details} price={cartPrice(event.prices.driver)}>
      {remaining && !remaining.unlimited ? <CheckoutNotice text={`${remaining.remaining ?? 0} driver spots left`} /> : null}
    </CheckoutItem>
    {notice ? <CheckoutNotice text={notice} /> : null}
    <CheckoutVehicle cars={cars} selectedId={carId} onSelect={setCarId} onAdd={() => router.push('/car/new')} busy={busy} />
    {event.prices.driver > 0 ? <CheckoutCoupon coupon={coupon} disabled={busy} /> : null}
    {amount > 0 && methods.length ? <CheckoutPayment methods={methods} provider={provider} onSelect={setProvider} busy={busy} /> : null}
    {amount > 0 && methods.length === 0 ? <Empty title="Payment unavailable" detail="This track has not enabled a payment method for driver admission yet." /> : null}
  </CheckoutCart>;
}

function BackButton({ eventId }: { eventId: number }) { return <Pressable accessibilityRole="button" onPress={() => router.canGoBack() ? router.back() : router.replace(`/event/${eventId}`)} style={({ pressed }) => [styles.backButton, pressed && styles.pressed]}><Text style={styles.backArrow}>‹</Text><Text style={styles.backText}>Event</Text></Pressable>; }
const styles = StyleSheet.create({
  backButton: { alignSelf: 'flex-start', minHeight: 40, flexDirection: 'row', alignItems: 'center', gap: 5, borderRadius: 12, borderWidth: 1, borderColor: palette.line, backgroundColor: palette.surface, paddingHorizontal: 13 },
  backArrow: { color: palette.accent, fontSize: 28, lineHeight: 30, marginTop: -2 },
  backText: { color: palette.ink, fontSize: 14, fontWeight: '900' },
  pressed: { opacity: .65 },
  successCard: { alignItems: 'center', gap: 10, paddingVertical: 28 },
  successIcon: { width: 58, height: 58, borderRadius: 29, backgroundColor: palette.successFill, alignItems: 'center', justifyContent: 'center' },
  successTitle: { color: palette.ink, fontSize: 21, fontWeight: '900' },
  centerCopy: { color: palette.muted, textAlign: 'center', lineHeight: 20 },
});
