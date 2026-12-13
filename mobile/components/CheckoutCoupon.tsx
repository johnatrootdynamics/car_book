import { useRef, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { Button, Card, Field } from '@/components/ui';
import { money } from '@/lib/format';
import { palette } from '@/lib/theme';

type Quote = { code: string; subtotal_cents: number; discount_cents: number; total_cents: number };
type Api = <T>(path: string, init?: RequestInit) => Promise<T>;

export function useCheckoutCoupon(api: Api, path: string, selection: object, subtotal: number) {
  const key = JSON.stringify([path, selection, subtotal]);
  const [code, setCode] = useState('');
  const [applied, setApplied] = useState<{ key: string; quote: Quote }>();
  const [requestKey, setRequestKey] = useState<string>();
  const [failure, setFailure] = useState<{ key: string; message: string }>();
  const sequence = useRef(0);
  const quote = applied?.key === key ? applied.quote : undefined;

  function changeCode(value: string) {
    sequence.current += 1;
    setCode(value);
    setApplied(undefined);
    setFailure(undefined);
    setRequestKey(undefined);
  }

  async function apply() {
    if (!code.trim()) return;
    const request = ++sequence.current;
    setRequestKey(key);
    setFailure(undefined);
    setApplied(undefined);
    try {
      const { coupon } = await api<{ coupon: Quote }>(path, {
        method: 'POST',
        body: JSON.stringify({ ...selection, coupon_preview: true, coupon_code: code.trim() }),
      });
      if (request !== sequence.current) return;
      setCode(coupon.code);
      setApplied({ key, quote: coupon });
    } catch (caught) {
      if (request !== sequence.current) return;
      setFailure({ key, message: caught instanceof Error ? caught.message : 'Could not check that coupon.' });
    } finally {
      if (request === sequence.current) setRequestKey(undefined);
    }
  }

  return {
    code, changeCode, apply, quote,
    checking: requestKey === key,
    error: failure?.key === key ? failure.message : '',
    ready: subtotal <= 0 || !code.trim() || !!quote,
    total: quote ? quote.total_cents / 100 : subtotal,
    checkoutFields: quote ? { coupon_code: quote.code, coupon_total_cents: quote.total_cents } : {},
  };
}

export function CheckoutCoupon({ coupon, disabled }: {
  coupon: ReturnType<typeof useCheckoutCoupon>; disabled?: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  return <View style={styles.section}>
    <Pressable accessibilityRole="button" accessibilityState={{ expanded }} onPress={() => setExpanded(value => !value)}>
      <Text style={styles.link}>{expanded ? 'Coupon code' : 'Have a coupon code?'}</Text>
    </Pressable>
    {expanded ? <Card style={styles.card}>
      <View style={styles.row}>
        <Field style={styles.input} accessibilityLabel="Coupon code" placeholder="Coupon code" maxLength={40}
          autoCapitalize="characters" autoCorrect={false} editable={!disabled}
          value={coupon.code} onChangeText={coupon.changeCode} onSubmitEditing={coupon.apply} />
        <Button tone="secondary" title={coupon.checking ? 'Checking…' : 'Apply'}
          disabled={disabled || coupon.checking || !coupon.code.trim()} onPress={coupon.apply} />
      </View>
      {coupon.quote ? <Text accessibilityLiveRegion="polite" style={styles.savings}>
        {coupon.quote.code} applied · {money(coupon.quote.discount_cents / 100)} off
      </Text> : null}
      {coupon.error ? <Text accessibilityRole="alert" style={styles.error}>{coupon.error}</Text> : null}
      {coupon.code ? <Pressable accessibilityRole="button" disabled={disabled} onPress={() => coupon.changeCode('')}><Text style={styles.link}>Clear code</Text></Pressable> : null}
    </Card> : null}
  </View>;
}

const styles = StyleSheet.create({
  section: { gap: 8 },
  card: { gap: 8 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  input: { flex: 1, minWidth: 0 },
  link: { color: palette.accent, fontWeight: '700', alignSelf: 'flex-start', paddingVertical: 6 },
  savings: { color: palette.green, fontWeight: '700' },
  error: { color: palette.red },
});
