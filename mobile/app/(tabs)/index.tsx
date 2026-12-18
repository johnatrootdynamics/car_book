import { router, useFocusEffect } from 'expo-router';
import { SymbolView } from 'expo-symbols';
import { useCallback, useState } from 'react';
import { Modal, Pressable, StyleSheet, Text, View } from 'react-native';
import QRCode from 'react-native-qrcode-svg';
import { DriverSpaceSwitch, type DriverSpace } from '@/components/DriverSpaceSwitch';
import { NotificationBell } from '@/components/NotificationBell';
import { Button, Card, Empty, Hero, Loading, Screen, SectionTitle, ui } from '@/components/ui';
import { eventDate } from '@/lib/format';
import { palette } from '@/lib/theme';
import type { TrackEvent } from '@/lib/types';
import { useAuth } from '@/providers/AuthProvider';
import { CommunityExperience } from './community';

type DriverHome = { waiver_alert: TrackEvent | null; inspection_qr: string | null };
type StaffHome = { stats: { upcoming_events: number; upcoming_drivers: number }; events: TrackEvent[] };
type VendorHome = { stats: { tickets: number; upcoming_events: number; profile_percent: number }; upcoming_events: TrackEvent[] };
type AdminHome = { stats: { tracks: number; staff: number; drivers: number; vendors: number } };

export default function HomeScreen() {
  const { account, api } = useAuth();
  const [data, setData] = useState<StaffHome | VendorHome | AdminHome | null>(null);
  const [error, setError] = useState('');
  const [driverSpace, setDriverSpace] = useState<DriverSpace>('track');

  const [driverHome, setDriverHome] = useState<DriverHome | null>(null);
  const [inspectionOpen, setInspectionOpen] = useState(false);

  useFocusEffect(useCallback(() => {
    if (account?.type !== 'user') return;
    let active = true;
    api<DriverHome>('/driver/dashboard')
      .then(result => { if (active) setDriverHome(result); })
      .catch(() => {});
    return () => { active = false; };
  }, [account, api]));

  useFocusEffect(useCallback(() => {
    if (!account || account.type === 'user') return;
    let active = true;
    const path = account.type === 'employee' ? '/staff/dashboard' : account.type === 'vendor' ? '/vendor/dashboard' : '/admin/dashboard';
    setData(null);
    setError('');
    api<StaffHome | VendorHome | AdminHome>(path)
      .then(result => { if (active) setData(result); })
      .catch(caught => { if (active) setError(caught instanceof Error ? caught.message : 'Try again in a moment.'); });
    return () => { active = false; };
  }, [account, api]));

  if (account?.type === 'user') {
    const spaceSwitch = <DriverSpaceSwitch active={driverSpace} onChange={setDriverSpace} />;
    return driverSpace === 'social'
      ? <CommunityExperience spaceSwitch={spaceSwitch} />
      : <Screen header={<View style={styles.driverHeader}>
        {spaceSwitch}
        <View style={styles.driverActions}>
          {driverHome?.inspection_qr ? <Pressable
            accessibilityRole="button"
            accessibilityLabel="Inspection QR code"
            onPress={() => setInspectionOpen(true)}
            style={styles.inspectionButton}
          >
            <SymbolView name={{ ios: 'qrcode', android: 'qr_code', web: 'qr_code' }} size={21} tintColor={palette.accent} />
          </Pressable> : null}
          <NotificationBell />
        </View>
      </View>} scroll={false}>
        {driverHome?.waiver_alert ? <WaiverWarning event={driverHome.waiver_alert} /> : null}
        {driverHome?.inspection_qr ? <Modal visible={inspectionOpen} transparent animationType="fade" onRequestClose={() => setInspectionOpen(false)}>
          <View style={styles.modalBackdrop}>
            <View accessibilityViewIsModal style={styles.qrSheet}>
              <Text accessibilityRole="header" style={ui.title}>Inspection QR code</Text>
              <View style={styles.qrCode}><QRCode value={driverHome.inspection_qr} size={220} quietZone={16} /></View>
              <Button title="Done" tone="secondary" onPress={() => setInspectionOpen(false)} />
            </View>
          </View>
        </Modal> : null}
      </Screen>;
  }
  if (!account || (!data && !error)) return <Loading />;
  if (account.type === 'employee' && data && 'events' in data) { const staff = data as StaffHome; const stats = staff.stats || { upcoming_events: staff.events.length, upcoming_drivers: 0 }; return <Screen>
    <Hero eyebrow={account.role === 'office_staff' ? 'Office staff' : 'Track staff'} title={account.track_name || 'Track operations'} subtitle="Fast access to the tools you use at the gate." />
    <View style={styles.stats}>{[['Events', stats.upcoming_events], ['Drivers', stats.upcoming_drivers]].map(([label, value]) => <Card key={String(label)} style={styles.stat}><Text style={styles.statValue}>{value}</Text><Text style={styles.statLabel}>{label}</Text></Card>)}</View>
    <SectionTitle title="Upcoming at your track" />
    {staff.events.length ? staff.events.slice(0, 6).map(event => <EventRow key={event.id} event={event} />) : <Empty title="No upcoming events" detail="New events will appear here." />}
  </Screen>; }
  if (account.type === 'vendor' && data && 'upcoming_events' in data) { const vendor = data as VendorHome; return <Screen>
    <Hero eyebrow="Vendor dashboard" title={account.business_name || account.name} subtitle="Your event schedule, admission, and business profile in one place." />
    <View style={styles.stats}>{[['Tickets', vendor.stats.tickets], ['Upcoming', vendor.stats.upcoming_events], ['Profile', `${vendor.stats.profile_percent}%`]].map(([label, value]) => <Card key={String(label)} style={styles.stat}><Text style={styles.statValue}>{value}</Text><Text style={styles.statLabel}>{label}</Text></Card>)}</View>
    <SectionTitle title="Upcoming events" />
    {vendor.upcoming_events.length ? vendor.upcoming_events.map(event => <EventRow key={event.id} event={event} />) : <Empty title="No vendor events yet" detail="Use More to find an event and purchase vendor admission." />}
  </Screen>; }
  if (account.type === 'admin' && data && 'stats' in data) { const admin = data as AdminHome; return <Screen>
    <Hero eyebrow="Enterprise administration" title={`Welcome, ${account.name.split(' ')[0]}`} subtitle="A live view of the TrackOps network." />
    <View style={styles.adminStats}>{[['Tracks', admin.stats.tracks], ['Staff', admin.stats.staff], ['Drivers', admin.stats.drivers], ['Vendors', admin.stats.vendors]].map(([label, value]) => <Card key={String(label)} style={styles.adminStat}><Text style={styles.statValue}>{value}</Text><Text style={styles.statLabel}>{label}</Text></Card>)}</View>
    <Pressable style={styles.scanAction} onPress={() => router.push('/(tabs)/more')}><View style={{ flex: 1 }}><Text style={styles.scanTitle}>Open enterprise tools</Text><Text style={styles.scanDetail}>Tracks, accounts, orders, RFID fulfillment, and settings.</Text></View><Text style={styles.arrow}>›</Text></Pressable>
  </Screen>; }
  return <Screen><Hero eyebrow={account.type} title={`Welcome, ${account.name}`} />{error ? <Empty title="Unable to load dashboard" detail={error} /> : null}</Screen>;
}

function EventRow({ event }: { event: TrackEvent }) { return <Pressable onPress={() => router.push(`/event/${event.id}`)}><Card style={styles.event}><View style={{ flex: 1 }}><Text style={ui.title}>{event.name}</Text><Text style={ui.body}>{eventDate(event.date)} · {event.track.name}</Text></View><Text style={styles.arrow}>›</Text></Card></Pressable>; }
function WaiverWarning({ event }: { event: TrackEvent }) {
  return <Pressable
    accessibilityRole="button"
    accessibilityLabel={`Waiver missing for ${event.name}. Complete waiver`}
    onPress={() => router.push({ pathname: '/event/[id]/waiver', params: { id: String(event.id) } })}
    style={styles.waiverWarning}
  >
    <SymbolView name={{ ios: 'exclamationmark.triangle.fill', android: 'warning', web: 'warning' }} tintColor={palette.red} size={23} />
    <View style={styles.warningCopy}>
      <Text style={styles.warningTitle}>Waiver missing</Text>
      <Text style={styles.warningName}>{event.name} · {eventDate(event.date)}</Text>
      <Text style={styles.warningTitle}>Complete waiver ›</Text>
    </View>
  </Pressable>;
}

const styles = StyleSheet.create({
  driverHeader: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12 },
  driverActions: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  inspectionButton: { width: 44, height: 44, borderWidth: 1, borderColor: palette.line, borderRadius: 12, alignItems: 'center', justifyContent: 'center', backgroundColor: palette.surface },
  modalBackdrop: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: 14, backgroundColor: 'rgba(3,8,17,.76)' },
  qrSheet: { width: '100%', maxWidth: 330, gap: 14, padding: 16, borderRadius: 14, borderWidth: 1, borderColor: palette.line, backgroundColor: palette.surface },
  qrCode: { alignSelf: 'center', borderRadius: 8, overflow: 'hidden', backgroundColor: 'white' },
  waiverWarning: { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 14, borderRadius: 12, borderWidth: 1, borderLeftWidth: 4, borderColor: palette.red, backgroundColor: palette.redSoft },
  warningCopy: { flex: 1, gap: 3 },
  warningTitle: { color: palette.red, fontSize: 14, fontWeight: '900' },
  warningName: { color: palette.ink, fontSize: 13, fontWeight: '700' },
  stats: { flexDirection: 'row', gap: 9 }, stat: { flex: 1, alignItems: 'center', paddingHorizontal: 4 }, adminStats: { flexDirection: 'row', flexWrap: 'wrap', gap: 9 }, adminStat: { width: '48%', alignItems: 'center' }, statValue: { color: palette.ink, fontSize: 23, fontWeight: '900' }, statLabel: { color: palette.muted, fontSize: 11, fontWeight: '700', marginTop: 2 }, event: { flexDirection: 'row', alignItems: 'center', gap: 12 }, arrow: { color: palette.accent, fontSize: 30, fontWeight: '400' }, scanAction: { backgroundColor: palette.primary, borderRadius: 19, padding: 17, flexDirection: 'row', alignItems: 'center', gap: 13 }, scanTitle: { color: 'white', fontSize: 17, fontWeight: '900' }, scanDetail: { color: palette.ink, fontSize: 13, marginTop: 3 },
});
