import { router, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { SymbolView } from 'expo-symbols';
import { useCallback, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { AttendeeEventTools } from '@/components/AttendeeEventTools';
import { DriverEventActions, EventOverview } from '@/components/EventInformation';
import { EventPasses } from '@/components/EventPasses';
import { EventWaiverAction } from '@/components/EventWaiverAction';
import { Button, Card, Empty, Hero, Loading, Screen, SectionTitle, ui } from '@/components/ui';
import { eventDate } from '@/lib/format';
import { palette } from '@/lib/theme';
import type { EventDetail } from '@/lib/types';
import { useAuth } from '@/providers/AuthProvider';

type EventTool = {
  title: string;
  detail: string;
  symbol: string;
  action?: 'general' | 'participants' | 'schedule' | 'lanes' | 'live' | 'history' | 'analytics';
  native?: 'scanner';
};

export default function EventDetailScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { account, api } = useAuth();
  const [event, setEvent] = useState<EventDetail | null>(null);
  const [failed, setFailed] = useState(false);

  useFocusEffect(useCallback(() => {
    if (!account || !['user', 'employee'].includes(account.type)) {
      setFailed(true);
      return;
    }
    const path = account.type === 'employee' ? `/staff/events/${id}` : `/driver/events/${id}`;
    api<{ event: EventDetail }>(path).then(body => setEvent(body.event)).catch(() => setFailed(true));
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
    {account?.type === 'user' ? <EventPasses key={event.id} event={event} /> : null}
    <EventOverview event={event}>
      {account?.type === 'employee' ? <View style={styles.ticketSummary}>
        <View style={styles.ticketSummaryHeader}><Text style={styles.ticketSummaryTitle}>Ticket attendance</Text><Text style={styles.ticketSummaryMeta}>Purchased / checked in</Text></View>
        <View style={styles.ticketStats}>
          {(['spectator', 'driver', 'vendor'] as const).map((category, index) => <View key={category} style={[styles.ticketStat, index > 0 && styles.ticketStatDivider]}>
            <Text style={styles.ticketStatValue}>{ticketSummary[category].purchased}/{ticketSummary[category].checked_in}</Text>
            <Text style={styles.ticketStatLabel}>{category === 'spectator' ? 'Spectators' : category === 'driver' ? 'Drivers' : 'Vendors'}</Text>
          </View>)}
        </View>
      </View> : null}
      {account?.type === 'user' && !event.is_past ? <EventWaiverAction event={event} /> : null}
    </EventOverview>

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

    {account?.type === 'user' ? <AttendeeEventTools key={event.id} event={event}
      onDetailsSaved={details => setEvent(current => current ? { ...current, ...details } : current)} /> : null}
    {account?.type === 'user' ? <DriverEventActions key={event.id} event={event} /> : null}
  </Screen>;
}

const styles = StyleSheet.create({
  ticketSummary: { marginTop: 16, paddingTop: 14, borderTopWidth: 1, borderTopColor: palette.line },
  ticketSummaryHeader: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12, marginBottom: 14 },
  ticketSummaryTitle: { color: palette.ink, fontSize: 15, fontWeight: '900' },
  ticketSummaryMeta: { color: palette.muted, fontSize: 11, fontWeight: '700' },
  ticketStats: { flexDirection: 'row' },
  ticketStat: { flex: 1, alignItems: 'center', gap: 4 },
  ticketStatDivider: { borderLeftWidth: 1, borderLeftColor: palette.line },
  ticketStatValue: { color: palette.ink, fontSize: 20, fontWeight: '900', fontVariant: ['tabular-nums'] },
  ticketStatLabel: { color: palette.muted, fontSize: 11, fontWeight: '700' },
  toolList: { paddingVertical: 2 },
  toolRow: { minHeight: 72, flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 12 },
  toolDivider: { borderTopWidth: 1, borderTopColor: palette.line },
  toolIcon: { width: 42, height: 42, borderRadius: 13, backgroundColor: palette.accentSoft, alignItems: 'center', justifyContent: 'center' },
  toolCopy: { flex: 1, gap: 2 },
  toolTitle: { color: palette.ink, fontSize: 16, fontWeight: '900' },
  arrow: { color: palette.accent, fontSize: 28 },
  pressed: { opacity: 0.6 },
});
