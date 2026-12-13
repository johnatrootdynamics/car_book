import { SymbolView } from 'expo-symbols';
import { type ReactNode, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { TrackLogo } from '@/components/TrackLogo';
import { Card, Screen } from '@/components/ui';
import { eventDate, money } from '@/lib/format';
import { palette } from '@/lib/theme';
import type { Car } from '@/lib/types';

export function cartPrice(amount: number) {
  return amount === 0 ? 'Free' : money(amount);
}

export function CheckoutCart({ title = 'Your cart', footer, children }: {
  title?: string; footer?: ReactNode; children: ReactNode;
}) {
  return <Screen footer={footer ? <View style={styles.column}>{footer}</View> : undefined}>
    <View style={[styles.column, styles.content]}>
      <Text accessibilityRole="header" style={styles.title}>{title}</Text>
      {children}
    </View>
  </Screen>;
}

export function CheckoutItem({ name, track, date, details, price, children }: {
  name: string;
  track: { name: string; logo_url?: string | null };
  date: string;
  details: string;
  price: string;
  children?: ReactNode;
}) {
  return <Card style={styles.item}>
    <View style={styles.itemHeader}>
      <TrackLogo url={track.logo_url} size={48} />
      <View style={styles.copy}>
        <Text style={styles.itemTitle}>{name}</Text>
        <Text style={styles.detail}>{track.name}</Text>
      </View>
      <Text style={styles.itemPrice}>{price}</Text>
    </View>
    <View style={styles.itemDetails}>
      <Text style={styles.detail}>{eventDate(date)}</Text>
      <Text style={styles.detail}>{details}</Text>
      {children}
    </View>
  </Card>;
}

export function CheckoutOptions({ title, children }: { title: string; children: ReactNode }) {
  return <View style={styles.section}>
    <Text accessibilityRole="header" style={styles.sectionTitle}>{title}</Text>
    <Card style={styles.options}>{children}</Card>
  </View>;
}

export function CheckoutChoice({ label, detail, mark, selected, divided, disabled, onPress }: {
  label: string; detail?: string; mark?: ReactNode; selected: boolean;
  divided?: boolean; disabled?: boolean; onPress: () => void;
}) {
  return <Pressable accessibilityRole="radio" accessibilityLabel={detail ? `${label}, ${detail}` : label}
    accessibilityState={{ checked: selected, disabled }} disabled={disabled} onPress={onPress}
    style={({ pressed }) => [styles.option, divided && styles.divider, selected && styles.optionSelected, pressed && styles.pressed]}>
    {mark}
    <View style={styles.optionCopy}>
      <Text style={styles.optionLabel}>{label}</Text>
      {detail ? <Text style={styles.detail}>{detail}</Text> : null}
    </View>
    <View style={[styles.radio, selected && styles.radioSelected]}>{selected ? <View style={styles.radioDot} /> : null}</View>
  </Pressable>;
}

export function CheckoutVehicle({ cars, selectedId, onSelect, onAdd, busy }: {
  cars: Car[]; selectedId?: number | null; onSelect: (id: number) => void; onAdd: () => void; busy: boolean;
}) {
  const [choosing, setChoosing] = useState(false);
  const selected = cars.find(car => car.id === selectedId);
  return <CheckoutOptions title="Primary vehicle">
    <View style={styles.option}>
      <View style={styles.symbolMark}>
        <SymbolView name={{ ios: 'car.side.fill', android: 'directions_car', web: 'directions_car' }} size={19} tintColor={palette.accent} accessible={false} />
      </View>
      <Text style={styles.vehicleLabel}>{selected?.label || 'Add a vehicle to continue'}</Text>
      {cars.length !== 1 ? <Pressable accessibilityRole="button" accessibilityLabel={cars.length ? 'Change vehicle' : 'Add vehicle'}
        accessibilityState={{ expanded: cars.length > 1 ? choosing : undefined, disabled: busy }} disabled={busy}
        onPress={cars.length ? () => setChoosing(open => !open) : onAdd} style={({ pressed }) => [styles.change, pressed && styles.pressed]}>
        <Text style={styles.actionText}>{cars.length ? (choosing ? 'Done' : 'Change') : 'Add vehicle'}</Text>
      </Pressable> : null}
    </View>
    {choosing && cars.length > 1 ? cars.map(car => <CheckoutChoice key={car.id} label={car.label}
      selected={selectedId === car.id} divided disabled={busy} onPress={() => { onSelect(car.id); setChoosing(false); }} />) : null}
  </CheckoutOptions>;
}

export function CheckoutPayment({ methods, provider, onSelect, busy }: {
  methods: { provider: string; label: string }[]; provider: string;
  onSelect: (provider: string) => void; busy: boolean;
}) {
  return <CheckoutOptions title="Payment">
    {methods.map((method, index) => <CheckoutChoice key={method.provider} label={method.label}
      mark={<ProviderMark provider={method.provider} />} selected={provider === method.provider}
      divided={index > 0} disabled={busy} onPress={() => onSelect(method.provider)} />)}
  </CheckoutOptions>;
}

function ProviderMark({ provider }: { provider: string }) {
  if (provider === 'paypal' || provider === 'stripe') return <View style={[styles.symbolMark, provider === 'paypal' ? styles.paypal : styles.stripe]}>
    <Text accessible={false} style={styles.providerLetter}>{provider === 'paypal' ? 'P' : 'S'}</Text>
  </View>;
  return <View style={styles.symbolMark}>
    <SymbolView name={{ ios: 'creditcard', android: 'credit_card', web: 'credit_card' }} size={18} tintColor={palette.accent} accessible={false} />
  </View>;
}

export function CheckoutNotice({ text, error = false }: { text: string; error?: boolean }) {
  return <Text accessibilityRole={error ? 'alert' : undefined} accessibilityLiveRegion="polite" style={error ? styles.error : styles.detail}>{text}</Text>;
}

export function CheckoutFooter({ total, error, children }: { total: string; error?: string; children: ReactNode }) {
  return <View style={styles.footerContent}>
    {error ? <CheckoutNotice text={error} error /> : null}
    <View style={styles.checkoutBar}>
      <View style={styles.totalBlock}>
        <Text style={styles.detail}>Total</Text>
        <Text style={styles.total}>{total}</Text>
      </View>
      <View style={styles.checkoutAction}>{children}</View>
    </View>
  </View>;
}

const styles = StyleSheet.create({
  column: { alignSelf: 'center', width: '100%', maxWidth: 580 },
  content: { gap: 18 },
  title: { color: palette.ink, fontSize: 26, fontWeight: '900' },
  item: { gap: 12, borderRadius: 12 },
  itemHeader: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 10 },
  copy: { flex: 1, minWidth: 100, gap: 3 },
  itemTitle: { color: palette.ink, fontSize: 16, fontWeight: '800' },
  itemPrice: { color: palette.ink, fontSize: 16, fontWeight: '800', fontVariant: ['tabular-nums'] },
  itemDetails: { gap: 4, paddingTop: 10, borderTopColor: palette.line, borderTopWidth: StyleSheet.hairlineWidth },
  detail: { color: palette.muted, fontSize: 13 },
  section: { gap: 7 },
  sectionTitle: { color: palette.ink, fontSize: 15, fontWeight: '800' },
  options: { padding: 0, overflow: 'hidden', borderRadius: 10 },
  option: { minHeight: 56, paddingHorizontal: 12, paddingVertical: 7, flexDirection: 'row', alignItems: 'center', gap: 10 },
  optionSelected: { backgroundColor: palette.accentSoft },
  optionCopy: { flex: 1, gap: 3 },
  optionLabel: { color: palette.ink, fontSize: 14, fontWeight: '700' },
  vehicleLabel: { flex: 1, color: palette.ink, fontSize: 14, fontWeight: '700' },
  symbolMark: { width: 34, height: 34, borderRadius: 8, backgroundColor: palette.navy, alignItems: 'center', justifyContent: 'center' },
  paypal: { backgroundColor: '#003087' },
  stripe: { backgroundColor: '#5148DF' },
  providerLetter: { color: 'white', fontSize: 18, fontWeight: '900' },
  change: { minHeight: 44, justifyContent: 'center', paddingHorizontal: 4 },
  actionText: { color: palette.accent, fontSize: 13, fontWeight: '800' },
  divider: { borderTopColor: palette.line, borderTopWidth: StyleSheet.hairlineWidth },
  radio: { width: 20, height: 20, borderRadius: 10, borderWidth: 1, borderColor: palette.muted, alignItems: 'center', justifyContent: 'center' },
  radioSelected: { borderColor: palette.accent },
  radioDot: { width: 10, height: 10, borderRadius: 5, backgroundColor: palette.accent },
  pressed: { opacity: .65 },
  footerContent: { gap: 8 },
  checkoutBar: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 14 },
  totalBlock: { gap: 2 },
  total: { color: palette.ink, fontSize: 22, fontWeight: '900', fontVariant: ['tabular-nums'] },
  checkoutAction: { flex: 1, minWidth: 140 },
  error: { color: palette.red, fontSize: 13, lineHeight: 18 },
});
