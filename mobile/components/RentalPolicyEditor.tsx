import { useState } from 'react';
import { Text, View } from 'react-native';

import { NativeDateTimeField } from '@/components/planning';
import type { ScheduleSession } from '@/components/RentalScheduleWizard';
import { Button, Card, Field, ui } from '@/components/ui';

type Terms = { start_time: string; end_time: string; price: string; driver_limit: number };
type Override = { blocked: true } | ({ blocked: false } & Terms);
export type RentalPolicy = Terms & { enabled: boolean; booking_days: number; overrides: Record<string, Override>; sessions?: ScheduleSession[] };

export function RentalPolicyEditor({ policy, day, busy, onSave, onClose }: {
  policy: RentalPolicy;
  day: string;
  busy: boolean;
  onSave: (values: Record<string, unknown>) => void;
  onClose: () => void;
}) {
  const override = policy.overrides[day];
  const [terms, setTerms] = useState<Terms>(override && !override.blocked ? override : policy);
  const [driverLimit, setDriverLimit] = useState(String(terms.driver_limit));

  return <Card style={ui.gap}>
    <Text accessibilityRole="header" style={ui.title}>Change hours</Text>
    <Text style={ui.body}>Set one automatic session for this date.</Text>
    <NativeDateTimeField label="Start time" mode="time" minuteInterval={1} value={dateFromTime(terms.start_time)} onChange={value => {
      if (value) setTerms(previous => ({ ...previous, start_time: value.toTimeString().slice(0, 5) }));
    }} />
    <NativeDateTimeField label="End time" mode="time" minuteInterval={1} value={dateFromTime(terms.end_time)} onChange={value => {
      if (value) setTerms(previous => ({ ...previous, end_time: value.toTimeString().slice(0, 5) }));
    }} />
    <View><Text style={ui.label}>Price (USD)</Text><Field accessibilityLabel="Price (USD)" value={terms.price} onChangeText={price => setTerms(previous => ({ ...previous, price }))} keyboardType="decimal-pad" /></View>
    <View><Text style={ui.label}>Driver limit</Text><Field accessibilityLabel="Driver limit" value={driverLimit} onChangeText={setDriverLimit} keyboardType="number-pad" /></View>
    <Button title="Save hours" onPress={() => onSave({ ...terms, driver_limit: driverLimit, action: 'custom', date: day })} disabled={busy} />
    <Button title="Cancel" tone="secondary" onPress={onClose} disabled={busy} />
  </Card>;
}

function dateFromTime(value: string) {
  const [hours, minutes] = value.split(':').map(Number);
  const result = new Date();
  result.setHours(hours, minutes, 0, 0);
  return result;
}
