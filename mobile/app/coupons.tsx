import { useFocusEffect } from 'expo-router';
import { useCallback, useState } from 'react';
import { Alert, Pressable, StyleSheet, Text, View } from 'react-native';

import { ChoiceChip, NativeDateTimeField } from '@/components/planning';
import { Button, Card, Empty, Field, Loading, Screen, ui } from '@/components/ui';
import { money } from '@/lib/format';
import { palette } from '@/lib/theme';
import { useAuth } from '@/providers/AuthProvider';

type Coupon = {
  id: number;
  code: string;
  percent: number;
  products: string[];
  event: string | null;
  expires_on: string | null;
  max_uses: number | null;
  per_customer: number | null;
  status: string;
  used: number;
  reserved: number;
  discount_cents: number;
};

type Dashboard = {
  coupons: Coupon[];
  products: Record<string, string>;
  events: { id: number; name: string; date: string }[];
};

const path = '/settings/coupons';
const emptyForm = { code: '', percent: '', max_uses: '', per_customer: '' };

function dateValue(date: Date | null) {
  if (!date) return '';
  return [date.getFullYear(), String(date.getMonth() + 1).padStart(2, '0'),
    String(date.getDate()).padStart(2, '0')].join('-');
}

export default function CouponsScreen() {
  const { account, api, loading } = useAuth();
  const allowed = account?.type === 'admin' || account?.role === 'office_staff';
  const [dashboard, setDashboard] = useState<Dashboard>();
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState(emptyForm);
  const [products, setProducts] = useState<string[]>([]);
  const [eventId, setEventId] = useState<number>();
  const [chooseEvent, setChooseEvent] = useState(false);
  const [expiresOn, setExpiresOn] = useState<Date | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    if (!allowed) return;
    try {
      setError('');
      setDashboard(await api<Dashboard>(path));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Could not load coupons.');
    }
  }, [allowed, api]);
  useFocusEffect(useCallback(() => { void load(); }, [load]));

  async function save(url: string, values?: object) {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      setDashboard(await api<Dashboard>(url, {
        method: 'POST', body: values ? JSON.stringify(values) : undefined,
      }));
      if (values) {
        setCreating(false);
        setForm(emptyForm);
        setEventId(undefined);
        setExpiresOn(null);
        setChooseEvent(false);
      }
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Could not save the coupon.');
    } finally {
      setBusy(false);
    }
  }

  if (loading) return <Loading />;
  if (!allowed) return <Screen><Empty title="Office access required" detail="Sign in with an account that can manage coupons." /></Screen>;
  if (!dashboard) return error
    ? <Screen><Empty title="Could not load coupons" detail={error} /><Button title="Try again" onPress={load} /></Screen>
    : <Loading />;

  function toggleProduct(product: string) {
    setProducts(current => current.includes(product) ? current.filter(item => item !== product) : [...current, product]);
    if (product === 'rental') {
      setEventId(undefined);
      setChooseEvent(false);
    }
  }

  const activeEvent = dashboard.events.find(event => event.id === eventId);
  return <Screen>
    <Button title={creating ? 'Cancel' : 'Create coupon'} tone={creating ? 'secondary' : 'primary'}
      disabled={busy} onPress={() => {
        if (!creating && account?.type === 'admin') setProducts(['rfid']);
        setCreating(!creating);
        setError('');
      }} />
    {error ? <Text accessibilityRole="alert" style={styles.error}>{error}</Text> : null}
    {creating ? <Card style={styles.form}>
      <View style={styles.fields}>
        <View style={styles.field}><Text style={ui.label}>Coupon code</Text><Field value={form.code} autoCapitalize="characters"
          autoCorrect={false} maxLength={40} placeholder="TRACKDAY20" onChangeText={code => setForm(current => ({ ...current, code }))} /></View>
        <View style={styles.field}><Text style={ui.label}>Percent off</Text><Field value={form.percent} keyboardType="number-pad"
          maxLength={3} placeholder="20" onChangeText={percent => setForm(current => ({ ...current, percent }))} /></View>
      </View>
      <Text style={ui.label}>Applies to</Text>
      <View style={styles.fields}>{Object.entries(dashboard.products).map(([key, label]) =>
        <ChoiceChip key={key} label={label} selected={products.includes(key)} onPress={() => toggleProduct(key)} />)}</View>
      {dashboard.events.length > 0 && !products.includes('rental') ? <>
        <Text style={ui.label}>Event</Text>
        <Button tone="secondary" title={activeEvent ? activeEvent.name : 'All events'} onPress={() => setChooseEvent(value => !value)} />
        {chooseEvent ? <View style={styles.fields}>
          <ChoiceChip label="All events" selected={!eventId} onPress={() => { setEventId(undefined); setChooseEvent(false); }} />
          {dashboard.events.map(event => <ChoiceChip key={event.id} label={event.name} selected={event.id === eventId}
            onPress={() => { setEventId(event.id); setChooseEvent(false); }} />)}
        </View> : null}
      </> : null}
      <View style={styles.fields}>
        <View style={styles.field}><Text style={ui.label}>Total uses</Text><Field value={form.max_uses} keyboardType="number-pad"
          maxLength={7} placeholder="Unlimited" onChangeText={max_uses => setForm(current => ({ ...current, max_uses }))} /></View>
        <View style={styles.field}><Text style={ui.label}>Uses per customer</Text><Field value={form.per_customer} keyboardType="number-pad"
          maxLength={7} placeholder="Unlimited" onChangeText={per_customer => setForm(current => ({ ...current, per_customer }))} /></View>
      </View>
      <Text style={ui.body}>Each completed order counts as one use.</Text>
      <NativeDateTimeField label="Last day to use" mode="date" optional value={expiresOn} onChange={setExpiresOn} minimumDate={new Date()} />
      <Button title={busy ? 'Saving…' : 'Save coupon'} disabled={busy || !form.code.trim() || !form.percent || !products.length}
        onPress={() => save(path, { ...form, products, event_id: eventId, expires_on: dateValue(expiresOn) })} />
    </Card> : null}

    {dashboard.coupons.map(coupon => <Card key={coupon.id} style={styles.form}>
      <View style={ui.between}><Text style={ui.title}>{coupon.code} · {coupon.percent}% off</Text><Text style={ui.body}>{coupon.status}</Text></View>
      <Text style={ui.body}>{[...coupon.products, coupon.event].filter(Boolean).join(' · ')}</Text>
      {coupon.expires_on || coupon.per_customer ? <Text style={ui.body}>
        {[coupon.expires_on ? `Through ${coupon.expires_on}` : '', coupon.per_customer ? `${coupon.per_customer} per customer` : ''].filter(Boolean).join(' · ')}
      </Text> : null}
      <View style={styles.fields}>
        <Text style={styles.metric}>{coupon.used}{coupon.max_uses ? ` / ${coupon.max_uses}` : ''} used</Text>
        <Text style={styles.metric}>{coupon.reserved} in checkout</Text>
        <Text style={styles.metric}>{money(coupon.discount_cents / 100)} in discounts</Text>
      </View>
      {coupon.status === 'Active' ? <Pressable accessibilityRole="button" disabled={busy}
        onPress={() => Alert.alert(`Revoke ${coupon.code}?`, 'New checkouts will stop accepting this code.', [
          { text: 'Cancel', style: 'cancel' },
          { text: 'Revoke', style: 'destructive', onPress: () => save(`${path}/${coupon.id}/revoke`) },
        ])}>
        <Text style={styles.revoke}>Revoke</Text>
      </Pressable> : null}
    </Card>)}
    {!dashboard.coupons.length && !creating ? <Empty title="No coupons yet" detail="Create a code to offer a checkout discount." /> : null}
  </Screen>;
}

const styles = StyleSheet.create({
  form: { gap: 10 },
  fields: { flexDirection: 'row', flexWrap: 'wrap', gap: 10 },
  field: { flex: 1, minWidth: 115, gap: 5 },
  metric: { color: palette.ink, fontWeight: '700' },
  revoke: { color: palette.red, fontWeight: '700', alignSelf: 'flex-start', paddingVertical: 6 },
  error: { color: palette.red },
});
