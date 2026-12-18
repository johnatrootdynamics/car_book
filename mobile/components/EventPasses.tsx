import * as Linking from 'expo-linking';
import { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import QRCode from 'react-native-qrcode-svg';

import { Button, Card, SectionTitle } from '@/components/ui';
import { palette } from '@/lib/theme';
import type { EventDetail } from '@/lib/types';

export function EventPasses({ event }: { event: EventDetail }) {
  const [ticketIndex, setTicketIndex] = useState(0);
  const tickets = event.tickets ?? [];
  const index = Math.min(ticketIndex, tickets.length - 1);
  const ticket = tickets[index];
  const { apple, google } = ticket?.wallet ?? {};

  if (!event.has_event_access) {
    return event.ticket_status ? <Text style={styles.unowned}>{event.ticket_status}</Text> : null;
  }

  return <>
    <SectionTitle title="Your tickets" />
    <Card style={styles.ticket}>
      <View style={styles.head}>
        <Text style={styles.title}>{ticket?.ticket_type ?? event.ticket_status}</Text>
        <Text style={[styles.status, !ticket?.checked_in_at && !event.is_past && styles.ready]}>
          {ticket?.checked_in_at ? 'Checked in' : event.is_past ? 'Event ended' : ticket ? 'Ready' : 'Confirmed'}
        </Text>
      </View>
      {tickets.length > 1 ? <View style={styles.pager}>
        <Button title="Previous" tone="secondary" disabled={index === 0} onPress={() => setTicketIndex(index - 1)} />
        <Text accessibilityLiveRegion="polite" style={styles.status}>{index + 1} of {tickets.length}</Text>
        <Button title="Next" tone="secondary" disabled={index === tickets.length - 1} onPress={() => setTicketIndex(index + 1)} />
      </View> : null}
      {ticket?.qr_value ? <View style={styles.qr} accessibilityLabel="Scannable event ticket QR code">
        <QRCode value={ticket.qr_value} size={184} quietZone={12} color="#111827" backgroundColor="white" />
        <Text selectable style={styles.code}>{ticket.code}</Text>
      </View> : null}
      {apple || google ? <View style={styles.wallets}>
        {apple ? <Button tone="secondary" title="Apple Wallet" onPress={() => Linking.openURL(apple)} /> : null}
        {google ? <Button tone="secondary" title="Google Wallet" onPress={() => Linking.openURL(google)} /> : null}
      </View> : null}
    </Card>
  </>;
}

const styles = StyleSheet.create({
  ticket: { gap: 10 },
  head: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
  title: { color: palette.ink, fontSize: 16, fontWeight: '900', flexShrink: 1 },
  status: { color: palette.muted, fontSize: 12, fontWeight: '800' },
  ready: { color: palette.green, backgroundColor: palette.greenSoft, paddingHorizontal: 8, paddingVertical: 4, borderRadius: 8 },
  unowned: { color: palette.muted, fontWeight: '800', fontSize: 13 },
  pager: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 4 },
  qr: { alignItems: 'center', alignSelf: 'center', backgroundColor: 'white', padding: 8, borderRadius: 10 },
  code: { color: '#475467', fontSize: 9 },
  wallets: { flexDirection: 'row', flexWrap: 'wrap', justifyContent: 'center', gap: 8 },
});
