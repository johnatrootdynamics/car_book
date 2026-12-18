import { router, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { SymbolView } from 'expo-symbols';
import { useCallback, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import QRCode from 'react-native-qrcode-svg';

import { Button, Card, Empty, Hero, Loading, Screen, SectionTitle, ui } from '@/components/ui';
import { eventDate, money } from '@/lib/format';
import { palette } from '@/lib/theme';
import type { TrackEvent } from '@/lib/types';
import { useAuth } from '@/providers/AuthProvider';

type Detail = TrackEvent & {
  can_manage_guests?: boolean;
  registration?: { checked_in_at: string | null; ticket_code: string; car: { label: string }; qr_value?: string } | null;
  vendors?: { id: number | null; business_name: string; website?: string; logo_url?: string }[];
  registration_count?: number;
  checked_in_count?: number;
  ticket_summary?: Record<'spectator' | 'driver' | 'vendor', { purchased: number; checked_in: number }>;
};

type EventTool = {
  title: string;
  detail: string;
  symbol: string;
  action?: 'general' | 'participants' | 'schedule' | 'lanes' | 'live' | 'history' | 'analytics';
  native?: 'scanner';
};

export default function EventDetailScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { account, api, openPortal } = useAuth();
  const [event, setEvent] = useState<Detail | null>(null);
  const [failed, setFailed] = useState(false);
  const [waiverError, setWaiverError] = useState('');
  const [showQr, setShowQr] = useState(false);

  useFocusEffect(useCallback(() => {
    if (!account || !['user', 'employee'].includes(account.type)) {
      setFailed(true);
      return;
    }
    const path = account.type === 'employee' ? `/staff/events/${id}` : `/driver/events/${id}`;
    api<{ event: Detail }>(path).then(body => setEvent(body.event)).catch(() => setFailed(true));
  }, [account, api, id]));

  if (!event && !failed) return <Loading />;
  if (!event) return <Screen><Empty title="Event unavailable" detail="This event is not available to your account." /></Screen>;

  const ticketSummary = event.ticket_summary ?? {
    spectator: { purchased: event.availability?.spectator?.sold ?? 0, checked_in: 0 },
    driver: { purchased: event.availability?.driver?.sold ?? 0, checked_in: event.checked_in_count ?? 0 },
    vendor: { purchased: event.availability?.vendor?.sold ?? 0, checked_in: 0 },
  };

  const tools: EventTool[] = account?.type === 'employee' ? [
    ...(account.role === 'office_staff' ? [
      { title: 'General & pricing', detail: 'Event details, capacity, tickets, layout, and voting', symbol: 'slider.horizontal.3', action: 'general' as const },
    ] : []),
    { title: 'Check in & inspect', detail: 'Scan tickets, find drivers, and complete inspections', symbol: 'qrcode.viewfinder', native: 'scanner' },
    { title: 'Participants', detail: 'Drivers, cars, classes, waivers, and status', symbol: 'person.2.fill', action: 'participants' },
    { title: 'Schedule', detail: 'Run times and class slots for this event', symbol: 'clock.fill', action: 'schedule' },
    { title: 'Lineup lanes', detail: 'Staging lanes and driver instructions', symbol: 'signpost.right.fill', action: 'lanes' },
    { title: 'Live track', detail: 'Current sessions, run groups, and timing', symbol: 'flag.checkered', action: 'live' },
    { title: 'Run history', detail: 'Completed sessions, participants, votes, and video', symbol: 'clock.arrow.circlepath', action: 'history' },
    ...(account.role === 'office_staff' ? [
      { title: 'Analytics', detail: 'Registration trends and class distribution', symbol: 'chart.bar.fill', action: 'analytics' as const },
    ] : []),
  ] : [];

  const openTool = (tool: EventTool) => {
    if (tool.native === 'scanner') {
      router.push({ pathname: '/(tabs)/scanner', params: { eventId: String(event.id), eventName: event.name } });
      return;
    }
    if (!tool.action) return;
    router.push({ pathname: '/event-tools/[id]/[action]', params: { id: String(event.id), action: tool.action } });
  };

  return <Screen>
    <Hero eyebrow={event.type === 'private' ? 'Private rental' : event.track.name} title={event.name} subtitle={`${eventDate(event.date)} · ${event.track.location}`} />
    <Card>
      <Text style={ui.title}>Event details</Text>
      {event.type === 'public' ? <View style={styles.line}><Text style={ui.body}>Driver admission</Text><Text style={styles.value}>{money(event.prices.driver)}</Text></View> : null}
      <View style={styles.line}><Text style={ui.body}>Capacity</Text><Text style={styles.value}>{event.availability?.driver?.unlimited ? 'Open' : `${event.availability?.driver?.remaining ?? 0} left`}</Text></View>
      {account?.type === 'employee' ? <View style={styles.ticketSummary}>
        <View style={styles.ticketSummaryHeader}><Text style={styles.ticketSummaryTitle}>Ticket attendance</Text><Text style={styles.ticketSummaryMeta}>Purchased / checked in</Text></View>
        <View style={styles.ticketStats}>
          {(['spectator', 'driver', 'vendor'] as const).map((category, index) => <View key={category} style={[styles.ticketStat, index > 0 && styles.ticketStatDivider]}>
            <Text style={styles.ticketStatValue}>{ticketSummary[category].purchased}/{ticketSummary[category].checked_in}</Text>
            <Text style={styles.ticketStatLabel}>{category === 'spectator' ? 'Spectators' : category === 'driver' ? 'Drivers' : 'Vendors'}</Text>
          </View>)}
        </View>
      </View> : null}
      {event.registration ? <View style={styles.booked}><Text style={styles.bookedTitle}>You’re registered</Text><Text style={styles.bookedText}>{event.registration.car.label}{event.registration.checked_in_at ? ' · Checked in' : ''}</Text></View> : null}
      {account?.type === 'user' && event.waiver_status === 'missing' ? <>
        <View style={styles.waiverRow}>
          <Text style={ui.body}>Driver waiver required</Text>
          <Pressable accessibilityRole="button" hitSlop={8} onPress={() => {
            setWaiverError('');
            void openPortal(`/user/events/${event.id}/my-event`).catch(() => setWaiverError('Unable to open the event waiver.'));
          }}>
            <Text style={styles.waiverAction}>Sign waiver</Text>
          </Pressable>
        </View>
        {waiverError ? <Text accessibilityRole="alert" style={styles.waiverError}>{waiverError}</Text> : null}
      </> : null}
    </Card>

    {account?.type === 'employee' ? <>
      <SectionTitle title="Event operations" />
      <Card style={styles.toolList}>
        {tools.map((tool, index) => <Pressable key={tool.title} onPress={() => openTool(tool)} style={({ pressed }) => [styles.toolRow, index > 0 && styles.toolDivider, pressed && styles.pressed]}>
          <View style={styles.toolIcon}><SymbolView name={{ ios: tool.symbol, android: tool.symbol, web: tool.symbol } as any} tintColor={palette.accent} size={21} /></View>
          <View style={styles.toolCopy}><Text style={styles.toolTitle}>{tool.title}</Text><Text style={ui.body}>{tool.detail}</Text></View>
          <Text style={styles.arrow}>›</Text>
        </Pressable>)}
      </Card>
    </> : null}

    {account?.type === 'user' && event.type === 'private' ? <>
      {event.can_manage_guests ? <Button title="Guest list & invites" tone="secondary" onPress={() => router.push(`/private-rentals/guests/${event.id}`)} /> : null}
      {event.registration?.qr_value ? <>
        <Button title={showQr ? 'Hide check-in QR' : 'View check-in QR'} tone="secondary" onPress={() => setShowQr(value => !value)} />
        {showQr ? <View style={styles.qr}><QRCode value={event.registration.qr_value} size={176} color="#111827" backgroundColor="white" /></View> : null}
      </> : null}
    </> : null}
    {account?.type === 'user' && event.type === 'public' ? <>
        <SectionTitle title="Tickets" />
        <Card style={styles.ticketMenu}>
          <Pressable disabled={!!event.registration || !!event.availability?.driver?.sold_out} onPress={() => router.push({ pathname: '/event/[id]/checkout', params: { id: String(event.id) } })} style={({ pressed }) => [styles.ticketRow, pressed && styles.pressed, (event.registration || event.availability?.driver?.sold_out) && styles.ticketDisabled]}>
            <View style={styles.ticketIcon}><SymbolView name={{ ios: 'car.fill', android: 'car.fill', web: 'car.fill' } as any} tintColor={palette.accent} size={22} /></View><View style={styles.ticketCopy}><Text style={styles.ticketTitle}>Driver admission</Text><Text style={ui.body}>{event.registration ? 'Already in your tickets' : event.availability?.driver?.sold_out ? 'Sold out' : `${money(event.prices.driver)} · One per driver`}</Text></View><Text style={styles.ticketAction}>{event.registration ? 'Owned' : event.availability?.driver?.sold_out ? 'Full' : 'Buy ›'}</Text>
          </Pressable>
          <Pressable disabled={!!event.availability?.spectator?.sold_out} onPress={() => router.push({ pathname: '/event/[id]/spectator-checkout', params: { id: String(event.id) } })} style={({ pressed }) => [styles.ticketRow, styles.ticketDivider, pressed && styles.pressed, event.availability?.spectator?.sold_out && styles.ticketDisabled]}>
            <View style={styles.ticketIcon}><SymbolView name={{ ios: 'person.2.fill', android: 'person.2.fill', web: 'person.2.fill' } as any} tintColor={palette.accent} size={22} /></View><View style={styles.ticketCopy}><Text style={styles.ticketTitle}>Spectator admission</Text><Text style={ui.body}>{event.availability?.spectator?.sold_out ? 'Sold out' : `${money(event.prices.spectator)} · Buy for your guests`}</Text></View><Text style={styles.ticketAction}>{event.availability?.spectator?.sold_out ? 'Full' : 'Buy ›'}</Text>
          </Pressable>
        </Card>
      <SectionTitle title="Vendors onsite" />
      {event.vendors?.length ? <View style={styles.vendorGrid}>{event.vendors.map((vendor, index) => <Card key={`${vendor.id}-${index}`} style={styles.vendor}><View style={styles.vendorLogo}><Text style={styles.vendorInitial}>{vendor.business_name.slice(0, 2).toUpperCase()}</Text></View><Text numberOfLines={2} style={styles.vendorName}>{vendor.business_name}</Text></Card>)}</View> : <Empty title="No vendors announced" detail="Paid event vendors will appear here." />}
    </> : null}
  </Screen>;
}

const styles = StyleSheet.create({
  qr: { alignSelf: 'center', backgroundColor: 'white', padding: 16, borderRadius: 10 },
  line: { flexDirection: 'row', justifyContent: 'space-between', paddingTop: 12, marginTop: 12, borderTopWidth: 1, borderTopColor: palette.line },
  value: { color: palette.ink, fontWeight: '900' },
  waiverRow: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 8, borderTopWidth: 1, borderTopColor: palette.line, paddingTop: 12, marginTop: 12 },
  waiverAction: { color: palette.accent, fontWeight: '800' },
  waiverError: { color: palette.red, marginTop: 6 },
  ticketSummary: { marginTop: 16, paddingTop: 14, borderTopWidth: 1, borderTopColor: palette.line },
  ticketSummaryHeader: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12, marginBottom: 14 },
  ticketSummaryTitle: { color: palette.ink, fontSize: 15, fontWeight: '900' },
  ticketSummaryMeta: { color: palette.muted, fontSize: 11, fontWeight: '700' },
  ticketStats: { flexDirection: 'row' },
  ticketStat: { flex: 1, alignItems: 'center', gap: 4 },
  ticketStatDivider: { borderLeftWidth: 1, borderLeftColor: palette.line },
  ticketStatValue: { color: palette.ink, fontSize: 20, fontWeight: '900', fontVariant: ['tabular-nums'] },
  ticketStatLabel: { color: palette.muted, fontSize: 11, fontWeight: '700' },
  booked: { backgroundColor: palette.greenSoft, borderRadius: 13, padding: 13, marginTop: 16 },
  bookedTitle: { color: palette.green, fontWeight: '900' },
  bookedText: { color: palette.green, marginTop: 3 },
  toolList: { paddingVertical: 2 },
  toolRow: { minHeight: 72, flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 12 },
  toolDivider: { borderTopWidth: 1, borderTopColor: palette.line },
  toolIcon: { width: 42, height: 42, borderRadius: 13, backgroundColor: palette.accentSoft, alignItems: 'center', justifyContent: 'center' },
  toolCopy: { flex: 1, gap: 2 },
  toolTitle: { color: palette.ink, fontSize: 16, fontWeight: '900' },
  arrow: { color: palette.accent, fontSize: 28 },
  pressed: { opacity: 0.6 },
  vendorGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 10 },
  vendor: { width: '48%', alignItems: 'center' },
  vendorLogo: { width: 76, height: 76, borderRadius: 20, backgroundColor: palette.navy, alignItems: 'center', justifyContent: 'center', marginBottom: 10 },
  vendorInitial: { color: 'white', fontWeight: '900', fontSize: 21 },
  vendorName: { color: palette.ink, textAlign: 'center', fontWeight: '800' },
  ticketMenu: { paddingVertical: 3 }, ticketRow: { minHeight: 76, flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 12 }, ticketDivider: { borderTopWidth: 1, borderTopColor: palette.line }, ticketDisabled: { opacity: .55 }, ticketIcon: { width: 44, height: 44, borderRadius: 14, backgroundColor: palette.accentSoft, alignItems: 'center', justifyContent: 'center' }, ticketCopy: { flex: 1 }, ticketTitle: { color: palette.ink, fontSize: 15, fontWeight: '900', marginBottom: 2 }, ticketAction: { color: palette.accent, fontSize: 12, fontWeight: '900' },
});
