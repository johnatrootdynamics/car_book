import { useFocusEffect, useLocalSearchParams } from 'expo-router';
import { useCallback, useState } from 'react';
import { Alert, Text } from 'react-native';

import { NativeDateTimeField } from '@/components/planning';
import { Button, Card, Empty, Loading, Screen, ui } from '@/components/ui';
import { dateFromValue, dateValue } from '@/lib/calendar';
import { eventDate, money, timeLabel } from '@/lib/format';
import { useAuth } from '@/providers/AuthProvider';

type Booking = {
  name: string; date: string; buyer_name: string; start_time: string; end_time: string;
  amount_cents: number; method: string; mode: string; can_move: boolean; can_refund: boolean;
  refund: { status: string; provider_refund_id: string | null } | null;
};

export default function RentalBookingScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api, account } = useAuth();
  const [booking, setBooking] = useState<Booking | null>(null);
  const [date, setDate] = useState<Date | null>(null);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const endpoint = `/staff/private-rentals/bookings/${id}`;
  const office = account?.type === 'employee' && account.role === 'office_staff';

  useFocusEffect(useCallback(() => {
    if (!office) return;
    let active = true;
    api<{ booking: Booking }>(endpoint).then(result => {
      if (!active) return;
      setBooking(result.booking);
      setDate(dateFromValue(result.booking.date));
    }).catch(error => { if (active) setMessage(error instanceof Error ? error.message : 'Unable to load the private day.'); });
    return () => { active = false; };
  }, [api, endpoint, office]));

  if (!office) return <Screen><Empty title="Office staff only" detail="Manage private days from an office staff account." /></Screen>;
  if (!booking) return message ? <Screen><Empty title="Booking unavailable" detail={message} /></Screen> : <Loading />;

  async function update(values: Record<string, unknown>, success: string) {
    if (busy) return;
    setBusy(true);
    setMessage('');
    try {
      const result = await api<{ booking: Booking }>(endpoint, { method: 'POST', body: JSON.stringify(values) });
      setBooking(result.booking);
      setDate(dateFromValue(result.booking.date));
      setMessage(success);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Unable to update the private day.');
    } finally {
      setBusy(false);
    }
  }

  const amount = money(booking.amount_cents / 100);
  const refund = () => {
    if (booking.refund) {
      void update({ action: 'refund', confirm: true }, 'Refund status updated.');
      return;
    }
    Alert.alert('Confirm full refund', `Return ${amount} to the original ${booking.method} payment? The date stays booked.`, [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Issue refund', style: 'destructive', onPress: () => update({ action: 'refund', confirm: true }, 'Refund status updated.') },
    ]);
  };

  return <Screen>
    <Card style={{ gap: 8 }}>
      <Text style={ui.title}>{booking.name}</Text>
      <Text style={ui.body}>{booking.buyer_name} · {eventDate(booking.date)}</Text>
      <Text style={ui.body}>{timeLabel(booking.start_time)}–{timeLabel(booking.end_time)}</Text>
    </Card>
    {message ? <Text accessibilityLiveRegion="polite" style={ui.body}>{message}</Text> : null}
    {booking.can_move ? <Card style={{ gap: 12 }}>
      <Text style={ui.title}>Change date</Text>
      <Text style={ui.body}>The hours and price stay the same. The buyer and guests receive the new date by email.</Text>
      <NativeDateTimeField label="New date" mode="date" value={date} minimumDate={new Date()} onChange={setDate} />
      <Button title="Save new date" disabled={busy || !date || dateValue(date) === booking.date}
        onPress={() => date && update({ action: 'move', date: dateValue(date) }, 'Private day moved.')} />
    </Card> : null}
    <Card style={{ gap: 12 }}>
      <Text style={ui.title}>Refund</Text>
      <Text style={ui.body}>{amount} · {booking.method} · {booking.mode}</Text>
      {booking.refund ? <Text style={ui.body}>Status: {booking.refund.status}{booking.refund.provider_refund_id ? ` · ${booking.refund.provider_refund_id}` : ''}</Text> : null}
      {booking.can_refund && !['succeeded', 'failed'].includes(booking.refund?.status ?? '') ?
        <Button title={booking.refund ? 'Check refund status' : `Refund ${amount}`} tone="secondary" onPress={refund} disabled={busy} /> : null}
    </Card>
  </Screen>;
}
