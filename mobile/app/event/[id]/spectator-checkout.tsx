import { router, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { SymbolView } from 'expo-symbols';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { CheckoutCoupon, useCheckoutCoupon } from '@/components/CheckoutCoupon';
import { cartPrice, CheckoutCart, CheckoutChoice, CheckoutFooter, CheckoutItem, CheckoutNotice, CheckoutOptions, CheckoutPayment } from '@/components/CheckoutCart';
import { Button, Card, Empty, Hero, Loading, Screen } from '@/components/ui';
import { timeLabel } from '@/lib/format';
import { openPaymentCheckout, supportsPayPalAppSwitch, type PaymentCheckout } from '@/lib/payment-checkout';
import { palette } from '@/lib/theme';
import type { TrackEvent } from '@/lib/types';
import { useAuth } from '@/providers/AuthProvider';

type TicketType = {
  id: number;
  name: string;
  price: number;
  max_per_order: number;
  availability: { remaining: number | null; unlimited: boolean; sold_out: boolean };
};
type PaymentMethod = { provider: string; label: string };
type CheckoutData = {
  event: TrackEvent;
  ticket_types: TicketType[];
  payment_methods: PaymentMethod[];
  buyer: { name: string; email: string };
};
type Order = {
  id: number;
  number: string;
  event_id: number;
  amount: number;
  ticket_count: number;
  payment_method: string;
  payment_mode: string;
  payment_status: string;
  failure_reason?: string | null;
};
type CheckoutResponse = PaymentCheckout & {
  order: Order;
  completed: boolean;
};

export default function SpectatorCheckoutScreen() {
  const params = useLocalSearchParams<{ id: string; checkout_status?: string; order_id?: string }>();
  const eventId = Number(params.id);
  const { account, api } = useAuth();
  const [data, setData] = useState<CheckoutData | null>(null);
  const [ticketTypeId, setTicketTypeId] = useState<number | null>(null);
  const [quantity, setQuantity] = useState(1);
  const [provider, setProvider] = useState('');
  const [order, setOrder] = useState<Order | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const load = useCallback(async () => {
    if (account?.type !== 'user' || !eventId) return;
    setLoading(true); setError('');
    try {
      const body = await api<CheckoutData>(`/driver/events/${eventId}/spectator-checkout`);
      setData(body);
      const firstAvailable = body.ticket_types.find(item => item.max_per_order > 0);
      setTicketTypeId(current => current && body.ticket_types.some(item => item.id === current && item.max_per_order > 0) ? current : firstAvailable?.id || null);
      setProvider(current => current && body.payment_methods.some(method => method.provider === current) ? current : body.payment_methods[0]?.provider || '');
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Unable to prepare spectator checkout.');
    } finally { setLoading(false); }
  }, [account, api, eventId]);

  const refreshOrder = useCallback(async (orderId: number) => {
    const body = await api<{ order: Order }>(`/driver/spectator-orders/${orderId}`);
    setOrder(body.order);
    if (body.order.payment_status === 'paid') {
      setNotice('Payment confirmed. Every spectator ticket now has its own QR code.');
      setError('');
    } else if (body.order.payment_status === 'failed') {
      setError(body.order.failure_reason || 'The payment could not be completed.');
    } else if (body.order.payment_status === 'canceled') {
      setNotice('Checkout was canceled. You can start again when ready.');
    } else {
      setNotice('Payment is still processing. Tickets appear only after confirmation.');
    }
    return body.order;
  }, [api]);

  useFocusEffect(useCallback(() => { load(); }, [load]));
  useEffect(() => {
    const returnedOrderId = Number(params.order_id || 0);
    if (!returnedOrderId) return;
    refreshOrder(returnedOrderId).catch(caught => setError(caught instanceof Error ? caught.message : 'Unable to check payment status.'));
  }, [params.checkout_status, params.order_id, refreshOrder]);

  const selectedType = data?.ticket_types.find(item => item.id === ticketTypeId);
  const maxQuantity = selectedType?.max_per_order ?? 0;
  useEffect(() => { setQuantity(current => Math.max(1, Math.min(current, maxQuantity))); }, [maxQuantity]);
  const subtotal = useMemo(() => (selectedType?.price || 0) * quantity, [quantity, selectedType?.price]);
  const path = `/driver/events/${eventId}/spectator-checkout`;
  const coupon = useCheckoutCoupon(api, path, { ticket_type_id: ticketTypeId, quantity }, subtotal);
  const total = coupon.total;

  const purchase = async () => {
    if (!ticketTypeId || !coupon.ready || (total > 0 && !provider) || !selectedType || quantity > maxQuantity) return;
    setBusy(true); setError(''); setNotice('');
    try {
      const result = await api<CheckoutResponse>(path, {
        method: 'POST',
        body: JSON.stringify({ ticket_type_id: ticketTypeId, quantity, payment_method: provider, paypal_app_switch: supportsPayPalAppSwitch, ...coupon.checkoutFields }),
      });
      setOrder(result.order);
      if (result.completed) {
        setNotice('Your spectator tickets and QR codes are ready.');
        return;
      }
      const outcome = await openPaymentCheckout(result, account?.email);
      if (outcome === 'success') await refreshOrder(result.order.id);
      else setNotice('No payment was completed. You can resume checkout when ready.');
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Unable to start checkout.');
    } finally { setBusy(false); }
  };

  if (account?.type !== 'user') return <Screen><Empty title="Driver account required" detail="Sign in as a driver to purchase spectator tickets." /></Screen>;
  if (loading && !data && !order) return <Loading />;
  if (order?.payment_status === 'paid') return <Screen>
    <Hero eyebrow="Payment confirmed" title={`${order.ticket_count} spectator ticket${order.ticket_count === 1 ? '' : 's'} ready`} subtitle="Each guest has a separate QR code for admission." />
    <Card style={styles.successCard}><View style={styles.successIcon}><SymbolView name={{ ios: 'checkmark', android: 'checkmark', web: 'checkmark' } as any} tintColor="white" size={28} /></View><Text style={styles.successTitle}>Order {order.number}</Text><Text style={styles.centerCopy}>The tickets were emailed to you and are available one at a time in the Tickets tab.</Text></Card>
    <Button title="View tickets for this event" onPress={() => router.replace({ pathname: '/(tabs)/tickets', params: { eventId: String(eventId) } })} />
    <Button tone="secondary" title="Back to event" onPress={() => router.replace(`/event/${eventId}`)} />
  </Screen>;
  if (!data) return <Screen><BackButton eventId={eventId} /><Empty title="Spectator checkout unavailable" detail={error || 'Try again in a moment.'} /><Button title="Try again" onPress={load} /></Screen>;

  const { event, payment_methods: methods } = data;
  const price = selectedType ? cartPrice(total) : '—';
  const start = event.start_time ? timeLabel(event.start_time) : '';
  const end = start && event.end_time ? timeLabel(event.end_time) : '';
  const details = [selectedType?.name || 'Spectator admission', end ? `${start}–${end}` : start].filter(Boolean).join(' · ');
  const payTitle = busy ? 'Preparing checkout…' : total === 0 && selectedType
    ? 'Confirm tickets' : provider === 'paypal' ? 'Pay with PayPal' : 'Continue to payment';

  return <CheckoutCart footer={<CheckoutFooter total={price} error={error}>
    <Button title={payTitle} onPress={purchase} disabled={busy || !ticketTypeId || !coupon.ready || (total > 0 && !provider) || quantity > maxQuantity} />
  </CheckoutFooter>}>
    {!router.canGoBack() ? <BackButton eventId={eventId} /> : null}
    <CheckoutItem name={event.name} track={event.track} date={event.date} details={details} price={selectedType ? cartPrice(subtotal) : '—'}>
      {selectedType ? <View style={styles.quantityRow}>
        <CheckoutNotice text={`${cartPrice(selectedType.price)} per ticket`} />
        <View style={styles.quantity}>
          <QuantityButton label="Remove one ticket" text="−" disabled={busy || quantity <= 1} onPress={() => setQuantity(value => Math.max(1, value - 1))} />
          <Text style={styles.quantityText} accessibilityLiveRegion="polite" accessibilityLabel={`Quantity ${quantity}`}>{quantity}</Text>
          <QuantityButton label="Add one ticket" text="+" disabled={busy || quantity >= maxQuantity} onPress={() => setQuantity(value => Math.min(maxQuantity, value + 1))} />
        </View>
      </View> : null}
    </CheckoutItem>
    {data.ticket_types.length > 1 ? <CheckoutOptions title="Admission">
      {data.ticket_types.map((ticket, index) => <CheckoutChoice key={ticket.id} label={ticket.name} divided={index > 0}
        detail={ticket.max_per_order <= 0 ? 'Sold out' : `${cartPrice(ticket.price)} per ticket`}
        selected={ticketTypeId === ticket.id} disabled={busy || ticket.max_per_order <= 0} onPress={() => setTicketTypeId(ticket.id)} />)}
    </CheckoutOptions> : null}
    {!selectedType ? <Empty title="Spectator tickets unavailable" detail="No spectator admission is currently available for this event." /> : null}
    {notice ? <CheckoutNotice text={notice} /> : null}
    {subtotal > 0 ? <CheckoutCoupon coupon={coupon} disabled={busy} /> : null}
    {total > 0 && methods.length ? <CheckoutPayment methods={methods} provider={provider} onSelect={setProvider} busy={busy} /> : null}
    {selectedType && total > 0 && methods.length === 0 ? <Empty title="Payment unavailable" detail="This track has not enabled a payment method for spectator admission yet." /> : null}
  </CheckoutCart>;
}

function QuantityButton({ label, text, disabled, onPress }: { label: string; text: string; disabled: boolean; onPress: () => void }) {
  return <Pressable accessibilityRole="button" accessibilityLabel={label} accessibilityState={{ disabled }}
    disabled={disabled} onPress={onPress} style={({ pressed }) => [styles.quantityButton, (pressed || disabled) && styles.pressed]}>
    <Text style={styles.quantityText}>{text}</Text>
  </Pressable>;
}

function BackButton({ eventId }: { eventId: number }) { return <Pressable accessibilityRole="button" onPress={() => router.canGoBack() ? router.back() : router.replace(`/event/${eventId}`)} style={({ pressed }) => [styles.backButton, pressed && styles.pressed]}><Text style={styles.backArrow}>‹</Text><Text style={styles.backText}>Event</Text></Pressable>; }
const styles = StyleSheet.create({
  backButton: { alignSelf: 'flex-start', minHeight: 40, flexDirection: 'row', alignItems: 'center', gap: 5, borderRadius: 12, borderWidth: 1, borderColor: palette.line, backgroundColor: palette.surface, paddingHorizontal: 13 },
  backArrow: { color: palette.accent, fontSize: 28, lineHeight: 30, marginTop: -2 },
  backText: { color: palette.ink, fontSize: 14, fontWeight: '900' },
  pressed: { opacity: .55 },
  quantityRow: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginTop: 4 },
  quantity: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  quantityButton: { width: 44, minHeight: 44, borderRadius: 8, backgroundColor: palette.accentSoft, alignItems: 'center', justifyContent: 'center' },
  quantityText: { color: palette.ink, minWidth: 20, textAlign: 'center', fontSize: 16, fontWeight: '800', fontVariant: ['tabular-nums'] },
  successCard: { alignItems: 'center', gap: 10, paddingVertical: 28 },
  successIcon: { width: 58, height: 58, borderRadius: 29, backgroundColor: palette.successFill, alignItems: 'center', justifyContent: 'center' },
  successTitle: { color: palette.ink, fontSize: 21, fontWeight: '900' },
  centerCopy: { color: palette.muted, textAlign: 'center', lineHeight: 20 },
});
