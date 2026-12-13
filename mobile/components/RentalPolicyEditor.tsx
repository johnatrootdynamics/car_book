import { useState } from 'react';
import { Switch, Text, View } from 'react-native';

import { NativeDateTimeField } from '@/components/planning';
import { Button, Card, Field, ui } from '@/components/ui';
import { dateFromValue, dateValue } from '@/lib/calendar';

type Terms = { start_time: string; end_time: string; price: string; driver_limit: number };
type Override = { blocked: true } | ({ blocked: false } & Terms);
export type RentalPolicy = Terms & { enabled: boolean; booking_days: number; overrides: Record<string, Override> };

function timeValue(value: Date) {
  return value.toTimeString().slice(0, 5);
}

export function RentalPolicyEditor({ policy, mode, day, today, busy, onSave, onClose }: {
  policy: RentalPolicy;
  mode: 'automatic' | 'override';
  day: string;
  today: string;
  busy: boolean;
  onSave: (values: Record<string, unknown>) => void;
  onClose: () => void;
}) {
  const automatic = mode === 'automatic';
  const termsFor = (date: string) => {
    const override = policy.overrides[date];
    return !automatic && override && !override.blocked ? override : policy;
  };
  const [date, setDate] = useState(day);
  const [terms, setTerms] = useState<Terms>(termsFor(day));
  const [enabled, setEnabled] = useState(policy.enabled);
  const [days, setDays] = useState(String(policy.booking_days));
  const [driverLimit, setDriverLimit] = useState(String(terms.driver_limit));

  const save = (action = 'custom') => onSave({
    ...terms, driver_limit: driverLimit,
    ...(automatic ? { enabled, booking_days: days } : { action, date }),
  });

  return <Card style={{ gap: 12 }}>
    <Text accessibilityRole="header" style={ui.title}>{automatic ? 'Automatic private days' : 'Change default hours or block a date'}</Text>
    {automatic ? <>
      <View style={ui.between}>
        <Text style={ui.body}>Automatically open private days</Text>
        <Switch accessibilityLabel="Automatically open private days" value={enabled} onValueChange={setEnabled} disabled={busy} />
      </View>
      <View><Text style={ui.label}>Days available in advance</Text><Field accessibilityLabel="Days available in advance" value={days} onChangeText={setDays} keyboardType="number-pad" /></View>
    </> : <>
      <NativeDateTimeField label="Date" mode="date" value={dateFromValue(date)} minimumDate={dateFromValue(today)} onChange={value => {
        if (!value) return;
        const next = dateValue(value);
        const nextTerms = termsFor(next);
        setDate(next);
        setTerms(nextTerms);
        setDriverLimit(String(nextTerms.driver_limit));
      }} />
      {policy.overrides[date]?.blocked ? <Text style={ui.body}>This date is blocked.</Text> : null}
    </>}
    <NativeDateTimeField label="Start time" mode="time" value={dateFromTime(terms.start_time)} onChange={value => value && setTerms(previous => ({ ...previous, start_time: timeValue(value) }))} />
    <NativeDateTimeField label="End time" mode="time" value={dateFromTime(terms.end_time)} onChange={value => value && setTerms(previous => ({ ...previous, end_time: timeValue(value) }))} />
    <View><Text style={ui.label}>Price (USD)</Text><Field accessibilityLabel="Price (USD)" value={terms.price} onChangeText={price => setTerms(previous => ({ ...previous, price }))} keyboardType="decimal-pad" /></View>
    <View><Text style={ui.label}>Driver limit</Text><Field accessibilityLabel="Driver limit" value={driverLimit} onChangeText={setDriverLimit} keyboardType="number-pad" /></View>
    <Button title={automatic ? 'Save availability defaults' : 'Save default hours for this date'} onPress={() => save()} disabled={busy} />
    {!automatic ? <>
      <Button title="Block date" tone="secondary" onPress={() => save('block')} disabled={busy} />
      {policy.overrides[date] ? <Button title="Use defaults" tone="secondary" onPress={() => save('reset')} disabled={busy} /> : null}
    </> : null}
    <Button title="Close" tone="secondary" onPress={onClose} disabled={busy} />
  </Card>;
}

function dateFromTime(value: string) {
  const [hours, minutes] = value.split(':').map(Number);
  const result = new Date();
  result.setHours(hours, minutes, 0, 0);
  return result;
}
