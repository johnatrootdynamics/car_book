import { router } from 'expo-router';
import { SymbolView } from 'expo-symbols';
import { Pressable, StyleSheet, Text, View, useWindowDimensions } from 'react-native';

import { Card, ui } from '@/components/ui';
import { palette } from '@/lib/theme';
import type { EventDetail } from '@/lib/types';

export function EventChecklist({ event }: { event: EventDetail }) {
  const { fontScale } = useWindowDimensions();
  const checklist = event.checklist;
  if (!checklist) return null;

  const canSignWaiver = checklist.waiver === 'missing' && !event.is_past;
  const steps = [
    { label: 'Ticket', status: 'Confirmed', complete: true, symbol: { ios: 'ticket', android: 'confirmation_number', web: 'confirmation_number' } as const },
    {
      label: 'Waiver',
      status: { signed: 'Signed', not_required: 'Not required', missing: canSignWaiver ? 'Sign waiver' : 'Signature needed' }[checklist.waiver],
      complete: checklist.waiver !== 'missing',
      attention: checklist.waiver === 'missing',
      symbol: { ios: 'doc.text', android: 'description', web: 'description' } as const,
      action: canSignWaiver ? () => router.push({ pathname: '/event/[id]/waiver', params: { id: String(event.id) } }) : undefined,
    },
    {
      label: 'Check-in', status: checklist.checked_in ? 'Checked in' : 'Pending', complete: checklist.checked_in,
      symbol: { ios: 'qrcode.viewfinder', android: 'qr_code_scanner', web: 'qr_code_scanner' } as const,
    },
    {
      label: 'Inspection',
      status: { passed: 'Passed', needs_attention: 'Needs attention', not_started: 'Pending' }[checklist.inspection],
      complete: checklist.inspection === 'passed',
      attention: checklist.inspection === 'needs_attention',
      symbol: { ios: 'wrench.adjustable', android: 'build', web: 'build' } as const,
    },
  ];

  return <Card style={styles.card}>
    <View style={styles.header}>
      <Text accessibilityRole="header" style={ui.title}>Event checklist</Text>
      <Text style={styles.progress}>{steps.filter(step => step.complete).length} of {steps.length} complete</Text>
    </View>
    <View style={styles.grid}>
      {steps.map(step => {
        const tone = step.complete ? palette.green : step.attention ? palette.red : palette.muted;
        const stepStyle = [styles.step, step.attention && styles.attention, fontScale > 1.25 && styles.wideStep];
        const content = <>
          <View style={[styles.icon, step.complete && styles.completeIcon, step.attention && styles.attentionIcon]}>
            <SymbolView name={step.complete ? { ios: 'checkmark', android: 'check', web: 'check' } : step.symbol} tintColor={tone} size={17} />
          </View>
          <View style={styles.copy}>
            <Text style={styles.label}>{step.label}</Text>
            <Text style={[styles.status, { color: tone }, step.action && styles.action]}>{step.status}</Text>
          </View>
        </>;
        return step.action
          ? <Pressable key={step.label} accessibilityRole="button" accessibilityLabel={step.status} onPress={step.action}
              style={({ pressed }) => [...stepStyle, pressed && styles.pressed]}>{content}</Pressable>
          : <View key={step.label} style={stepStyle}>{content}</View>;
      })}
    </View>
  </Card>;
}

const styles = StyleSheet.create({
  card: { gap: 12 },
  header: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'baseline', justifyContent: 'space-between', gap: 6 },
  progress: { color: palette.muted, fontSize: 13, fontWeight: '700' },
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  step: { width: '48%', flexGrow: 1, minHeight: 58, flexDirection: 'row', alignItems: 'center', gap: 8, padding: 8,
    backgroundColor: palette.canvas, borderColor: palette.line, borderWidth: 1, borderRadius: 8 },
  wideStep: { width: '100%' },
  attention: { backgroundColor: palette.redSoft, borderColor: palette.dangerFill },
  icon: { width: 30, height: 30, borderRadius: 7, alignItems: 'center', justifyContent: 'center' },
  completeIcon: { backgroundColor: palette.greenSoft },
  attentionIcon: { backgroundColor: palette.canvas },
  copy: { flex: 1, gap: 2 },
  label: { color: palette.ink, fontSize: 14, fontWeight: '800' },
  status: { fontSize: 12, fontWeight: '600' },
  action: { fontWeight: '800', textDecorationLine: 'underline' },
  pressed: { opacity: .7 },
});
