import { router } from 'expo-router';
import { SymbolView } from 'expo-symbols';
import { type PropsWithChildren } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { Button, Card, Empty, SectionTitle, ui } from '@/components/ui';
import { money } from '@/lib/format';
import { palette } from '@/lib/theme';
import type { EventDetail } from '@/lib/types';

export function EventOverview({ event, children }: PropsWithChildren<{ event: EventDetail }>) {
  return <Card>
    <Text accessibilityRole="header" style={ui.title}>Event details</Text>
    {event.type === 'public' && !event.has_driver_ticket && !event.is_past ? <View style={styles.line}>
      <Text style={ui.body}>Driver admission</Text>
      <Text style={styles.value}>{money(event.prices.driver)}</Text>
    </View> : null}
    {event.availability ? <View style={styles.line}>
      <Text style={ui.body}>Capacity</Text>
      <Text style={styles.value}>{event.availability?.driver?.unlimited ? 'Open' : `${event.availability?.driver?.remaining ?? 0} left`}</Text>
    </View> : null}
    {children}
    {event.registration ? <View style={styles.booked}>
      <Text style={styles.bookedTitle}>You’re registered</Text>
      <Text style={styles.bookedText}>{event.registration.car.label}{event.registration.checked_in_at ? ' · Checked in' : ''}</Text>
    </View> : null}
  </Card>;
}

export function DriverEventActions({ event }: { event: EventDetail }) {
  const eventId = String(event.id);
  if (event.type === 'private') {
    return event.can_manage_guests
      ? <Button title="Guest list & invites" tone="secondary" onPress={() => router.push(`/private-rentals/guests/${eventId}`)} />
      : null;
  }

  if (event.type !== 'public' || event.is_past) return null;
  const showDriverAdmission = !event.has_driver_ticket;
  const driverSoldOut = !!event.availability?.driver?.sold_out;
  const spectatorSoldOut = !!event.availability?.spectator?.sold_out;

  return <>
    <SectionTitle title={event.has_event_access ? 'Buy more tickets' : 'Buy tickets'} />
    <Card style={styles.ticketMenu}>
      {showDriverAdmission ? <Pressable
        accessibilityRole="button"
        disabled={driverSoldOut}
        onPress={() => router.push({ pathname: '/event/[id]/checkout', params: { id: eventId } })}
        style={({ pressed }) => [styles.ticketRow, pressed && styles.pressed, driverSoldOut && styles.ticketDisabled]}
      >
        <View style={styles.ticketIcon}>
          <SymbolView name={{ ios: 'car.fill', android: 'directions_car', web: 'directions_car' }} tintColor={palette.accent} size={22} />
        </View>
        <View style={styles.ticketCopy}>
          <Text style={styles.ticketTitle}>Driver admission</Text>
          <Text style={ui.body}>{driverSoldOut ? 'Sold out' : `${money(event.prices.driver)} · One per driver`}</Text>
        </View>
        <Text style={styles.ticketAction}>Buy ›</Text>
      </Pressable> : null}
      <Pressable
        accessibilityRole="button"
        disabled={spectatorSoldOut}
        onPress={() => router.push({ pathname: '/event/[id]/spectator-checkout', params: { id: eventId } })}
        style={({ pressed }) => [styles.ticketRow, showDriverAdmission && styles.ticketDivider, pressed && styles.pressed, spectatorSoldOut && styles.ticketDisabled]}
      >
        <View style={styles.ticketIcon}>
          <SymbolView name={{ ios: 'person.2.fill', android: 'group', web: 'group' }} tintColor={palette.accent} size={22} />
        </View>
        <View style={styles.ticketCopy}>
          <Text style={styles.ticketTitle}>Spectator admission</Text>
          <Text style={ui.body}>{spectatorSoldOut ? 'Sold out' : `${money(event.prices.spectator)} · Buy for your guests`}</Text>
        </View>
        <Text style={styles.ticketAction}>Buy ›</Text>
      </Pressable>
    </Card>

    <SectionTitle title="Vendors onsite" />
    {event.vendors?.length ? <View style={styles.vendorGrid}>
      {event.vendors.map((vendor, index) => <Card key={`${vendor.id}-${index}`} style={styles.vendor}>
        <View style={styles.vendorLogo}><Text style={styles.vendorInitial}>{vendor.business_name.slice(0, 2).toUpperCase()}</Text></View>
        <Text numberOfLines={2} style={styles.vendorName}>{vendor.business_name}</Text>
      </Card>)}
    </View> : <Empty title="No vendors announced" detail="Paid event vendors will appear here." />}
  </>;
}

const styles = StyleSheet.create({
  line: { flexDirection: 'row', justifyContent: 'space-between', paddingTop: 12, marginTop: 12, borderTopWidth: 1, borderTopColor: palette.line },
  value: { color: palette.ink, fontWeight: '900' },
  booked: { backgroundColor: palette.greenSoft, borderRadius: 13, padding: 13, marginTop: 16 },
  bookedTitle: { color: palette.green, fontWeight: '900' },
  bookedText: { color: palette.green, marginTop: 3 },
  pressed: { opacity: 0.6 },
  vendorGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 10 },
  vendor: { width: '48%', alignItems: 'center' },
  vendorLogo: { width: 76, height: 76, borderRadius: 20, backgroundColor: palette.navy, alignItems: 'center', justifyContent: 'center', marginBottom: 10 },
  vendorInitial: { color: 'white', fontWeight: '900', fontSize: 21 },
  vendorName: { color: palette.ink, textAlign: 'center', fontWeight: '800' },
  ticketMenu: { paddingVertical: 3 },
  ticketRow: { minHeight: 76, flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 12 },
  ticketDivider: { borderTopWidth: 1, borderTopColor: palette.line },
  ticketDisabled: { opacity: .55 },
  ticketIcon: { width: 44, height: 44, borderRadius: 14, backgroundColor: palette.accentSoft, alignItems: 'center', justifyContent: 'center' },
  ticketCopy: { flex: 1 },
  ticketTitle: { color: palette.ink, fontSize: 15, fontWeight: '900', marginBottom: 2 },
  ticketAction: { color: palette.accent, fontSize: 12, fontWeight: '900' },
});
