import { PropsWithChildren, ReactNode } from 'react';
import { useSegments } from 'expo-router';
import { ActivityIndicator, Pressable, ScrollView, StyleProp, StyleSheet, Text, TextInput, TextInputProps, View, ViewStyle, type ScrollViewProps } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { palette, shadow } from '@/lib/theme';
import { BrandLogo } from '@/components/BrandLogo';

export function Screen({ children, scroll = true, showBrand = false, header, footer, keyboardShouldPersistTaps }: PropsWithChildren<{
  scroll?: boolean;
  showBrand?: boolean;
  header?: ReactNode;
  footer?: ReactNode;
  keyboardShouldPersistTaps?: ScrollViewProps['keyboardShouldPersistTaps'];
}>) {
  const segments = useSegments();
  const firstSegment = String(segments[0] || '');
  const ownsTopSafeArea = !firstSegment || firstSegment === '(tabs)' || firstSegment === 'login' || firstSegment === 'change-password';
  const brand = showBrand ? <View style={styles.brandBar}><BrandLogo width={190} /></View> : null;
  const contentStyle = [styles.content, header ? styles.contentWithHeader : null];
  const content = scroll ? <ScrollView contentContainerStyle={contentStyle} keyboardShouldPersistTaps={keyboardShouldPersistTaps}>{brand}{children}</ScrollView> : <View style={contentStyle}>{brand}{children}</View>;
  return <SafeAreaView edges={ownsTopSafeArea ? ['top'] : []} style={styles.screen}>
    {header ? <View style={styles.screenHeader}>{header}</View> : null}
    {content}
    {footer ? <SafeAreaView edges={['bottom']} style={styles.screenFooter}>{footer}</SafeAreaView> : null}
  </SafeAreaView>;
}

export function Hero({ eyebrow, title, subtitle }: { eyebrow?: string; title: string; subtitle?: string }) {
  return <View style={styles.hero}>
    {eyebrow ? <Text style={styles.eyebrow}>{eyebrow}</Text> : null}
    <Text style={styles.heroTitle}>{title}</Text>
    {subtitle ? <Text style={styles.heroSubtitle}>{subtitle}</Text> : null}
  </View>;
}

export function Card({ children, style }: PropsWithChildren<{ style?: StyleProp<ViewStyle> }>) {
  return <View style={[styles.card, style]}>{children}</View>;
}

export function Field(props: TextInputProps) {
  return <TextInput placeholderTextColor={palette.muted} selectionColor={palette.accent} keyboardAppearance="dark" {...props} style={[styles.field, props.style]} />;
}

export function Button({ title, onPress, tone = 'primary', disabled = false }: { title: string; onPress: () => void; tone?: 'primary' | 'secondary' | 'danger'; disabled?: boolean }) {
  return <Pressable disabled={disabled} onPress={onPress} style={({ pressed }) => [styles.button, tone === 'secondary' && styles.secondaryButton, tone === 'danger' && styles.dangerButton, (pressed || disabled) && { opacity: .7 }]}>
    <Text style={[styles.buttonText, tone === 'secondary' && styles.secondaryButtonText]}>{title}</Text>
  </Pressable>;
}

export function SectionTitle({ title, action }: { title: string; action?: ReactNode }) {
  return <View style={styles.sectionTitle}><Text style={styles.sectionTitleText}>{title}</Text>{action}</View>;
}

export function Empty({ title, detail }: { title: string; detail: string }) {
  return <Card style={styles.empty}><Text style={styles.emptyTitle}>{title}</Text><Text style={styles.body}>{detail}</Text></Card>;
}

export function Loading() {
  return <View style={styles.loading}><BrandLogo /><ActivityIndicator color={palette.accent} size="large" /></View>;
}

export const ui = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center' },
  between: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  title: { color: palette.ink, fontSize: 18, fontWeight: '800' },
  body: { color: palette.muted, fontSize: 14, lineHeight: 20 },
  label: { color: palette.ink, fontSize: 13, fontWeight: '700', marginBottom: 7 },
  pill: { backgroundColor: palette.accentSoft, borderRadius: 999, paddingHorizontal: 10, paddingVertical: 5 },
  pillText: { color: palette.accent, fontSize: 12, fontWeight: '800' },
  gap: { gap: 12 },
});

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: palette.canvas },
  screenHeader: { paddingTop: 4, paddingHorizontal: 18 },
  screenFooter: { paddingHorizontal: 18, paddingVertical: 12, borderTopWidth: 1, borderTopColor: palette.line, backgroundColor: palette.surface },
  brandBar: { paddingBottom: 14, borderBottomWidth: 1, borderBottomColor: palette.line },
  content: { flexGrow: 1, padding: 18, paddingBottom: 36, gap: 16 },
  contentWithHeader: { paddingTop: 10 },
  hero: { backgroundColor: palette.navy, borderRadius: 8, borderLeftWidth: 3, borderLeftColor: palette.primary, padding: 22, minHeight: 142, justifyContent: 'flex-end', ...shadow },
  eyebrow: { color: palette.accent, fontSize: 12, fontWeight: '800', letterSpacing: 1.3, marginBottom: 8, textTransform: 'uppercase' },
  heroTitle: { color: 'white', fontSize: 28, lineHeight: 32, fontWeight: '900' },
  heroSubtitle: { color: palette.muted, fontSize: 14, lineHeight: 20, marginTop: 8 },
  card: { backgroundColor: palette.surface, borderRadius: 8, borderWidth: 1, borderColor: palette.line, padding: 16, ...shadow },
  field: { height: 52, borderWidth: 1, borderColor: palette.line, borderRadius: 6, backgroundColor: palette.canvas, paddingHorizontal: 15, color: palette.ink, fontSize: 16 },
  button: { minHeight: 50, borderRadius: 6, backgroundColor: palette.primary, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 18 },
  buttonText: { color: 'white', fontWeight: '800', fontSize: 15 },
  secondaryButton: { backgroundColor: palette.surface, borderWidth: 1, borderColor: palette.line },
  secondaryButtonText: { color: palette.ink },
  dangerButton: { backgroundColor: palette.dangerFill },
  sectionTitle: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginTop: 2 },
  sectionTitleText: { color: palette.ink, fontSize: 19, fontWeight: '900' },
  empty: { alignItems: 'center', paddingVertical: 28 },
  emptyTitle: { color: palette.ink, fontSize: 16, fontWeight: '800', marginBottom: 5 },
  body: { color: palette.muted, textAlign: 'center', lineHeight: 20 },
  loading: { flex: 1, gap: 28, alignItems: 'center', justifyContent: 'center', backgroundColor: palette.canvas },
});
