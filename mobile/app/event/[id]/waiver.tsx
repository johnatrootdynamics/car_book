import { router, useLocalSearchParams } from 'expo-router';
import { useEffect, useState } from 'react';
import { ActivityIndicator, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { WebView } from 'react-native-webview';

import { Button, ui } from '@/components/ui';
import { palette } from '@/lib/theme';
import { useAuth } from '@/providers/AuthProvider';

type SigningLink = { status: 'ready'; waiver_id: number; signing_url: string; return_url: string };
type SigningResponse = SigningLink | { status: 'preparing' | 'signed' | 'not_required' };
type ScreenState =
  | { step: 'opening' }
  | { step: 'signing'; link: SigningLink }
  | { step: 'confirming'; waiverId: number }
  | { step: 'error'; message: string; waiverId?: number };

function providerPage(url: string) {
  const destination = new URL(url);
  return destination.protocol === 'https:' && destination.hostname.endsWith('.boldsign.com')
    && !destination.username && !destination.password && !destination.port;
}

function completionPage(url: string, returnUrl: string) {
  const destination = new URL(url);
  const expected = new URL(returnUrl);
  return destination.origin === expected.origin && destination.pathname === expected.pathname;
}

const wait = (ms: number) => new Promise<void>(resolve => setTimeout(resolve, ms));

export default function EventWaiverScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { account, api, loading } = useAuth();
  const [screen, setScreen] = useState<ScreenState>({ step: 'opening' });
  const path = `/driver/events/${id}/waiver`;

  useEffect(() => {
    if (loading || (screen.step !== 'opening' && screen.step !== 'confirming')) return;
    if (account?.type !== 'user' || !/^\d+$/.test(id ?? '')) {
      setScreen({ step: 'error', message: 'Sign in as a registered driver to open this waiver.' });
      return;
    }
    const controller = new AbortController();
    const { signal } = controller;
    const waiverId = screen.step === 'confirming' ? screen.waiverId : undefined;
    function returnToEvent() {
      if (router.canGoBack()) router.back();
      else router.replace({ pathname: '/event/[id]', params: { id } });
    }

    async function run() {
      try {
        for (let attempt = 0; attempt < 5 && !signal.aborted; attempt++) {
          if (waiverId !== undefined) {
            const result = await api<{ status: string }>(`${path}/${waiverId}/confirm`, { method: 'POST', signal });
            if (signal.aborted) return;
            if (result.status === 'signed' || result.status === 'not_required') return returnToEvent();
            if (['declined', 'expired', 'failed'].includes(result.status)) throw new Error('This waiver was not signed. Reopen it to try again.');
          } else {
            const result = await api<SigningResponse>(`${path}/signing`, { method: 'POST', signal });
            if (signal.aborted) return;
            if (result.status === 'signed' || result.status === 'not_required') return returnToEvent();
            if (result.status === 'ready') {
              if (!providerPage(result.signing_url)) throw new Error('The signing link could not be opened.');
              setScreen({ step: 'signing', link: result });
              return;
            }
          }
          if (attempt < 4) await wait(2000);
        }
        if (!signal.aborted) setScreen({ step: 'error', waiverId, message: waiverId === undefined
          ? 'The waiver is still being prepared. Try opening it again in a moment.'
          : 'BoldSign has not confirmed your signature yet. Check again in a moment.' });
      } catch (error) {
        if (!signal.aborted) setScreen({ step: 'error', message: error instanceof Error ? error.message : 'The waiver could not be opened.' });
      }
    }

    void run();
    return () => controller.abort();
  }, [account?.type, api, id, loading, path, screen]);

  if (screen.step === 'signing') {
    const { link } = screen;
    return <SafeAreaView edges={['bottom']} style={styles.screen}>
      <WebView
        source={{ uri: link.signing_url }}
        originWhitelist={['*']}
        incognito
        setSupportMultipleWindows={false}
        startInLoadingState
        renderLoading={() => <WaiverProgress label="Opening waiver…" />}
        onError={() => setScreen(current => current.step === 'signing'
          ? { step: 'error', message: 'The signing page did not load. Please try again.' } : current)}
        onShouldStartLoadWithRequest={request => {
          try {
            if (request.isTopFrame === false) {
              return request.url === 'about:blank' || new URL(request.url).protocol === 'https:';
            }
            if (completionPage(request.url, link.return_url)) {
              setScreen({ step: 'confirming', waiverId: link.waiver_id });
              return false;
            }
            return providerPage(request.url);
          } catch {
            return false;
          }
        }}
      />
    </SafeAreaView>;
  }

  return <View style={styles.screen}>
    {screen.step === 'error' ? <View style={styles.status}>
      <Text accessibilityRole="alert" style={[ui.body, styles.message]}>{screen.message}</Text>
      <Button title={screen.waiverId === undefined ? 'Open waiver again' : 'Check status'} onPress={() => {
        setScreen(screen.waiverId === undefined ? { step: 'opening' } : { step: 'confirming', waiverId: screen.waiverId });
      }} />
    </View> : <WaiverProgress label={screen.step === 'confirming' ? 'Confirming your signature…' : 'Preparing waiver…'} />}
  </View>;
}

function WaiverProgress({ label }: { label: string }) {
  return <View style={styles.progress} accessibilityLiveRegion="polite">
    <ActivityIndicator color={palette.accent} size="large" />
    <Text style={ui.body}>{label}</Text>
  </View>;
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: palette.canvas },
  progress: { ...StyleSheet.absoluteFill, alignItems: 'center', justifyContent: 'center', gap: 12, backgroundColor: palette.canvas },
  status: { flex: 1, justifyContent: 'center', padding: 24, gap: 16 },
  message: { textAlign: 'center' },
});
