import { useCallback, useState } from 'react';
import { Redirect, router, Stack, useFocusEffect } from 'expo-router';
import { Image, Text } from 'react-native';

import { Button, Card, Hero, Loading, Screen, ui } from '@/components/ui';
import { useAuth } from '@/providers/AuthProvider';

type DriverProfile = {
  name: string;
  username: string;
  image_url: string | null;
  driver_class: string;
  connections: number;
};

export default function DriverProfileScreen() {
  const { account, api } = useAuth();
  const [profile, setProfile] = useState<DriverProfile>();
  const [error, setError] = useState('');

  useFocusEffect(useCallback(() => {
    if (account?.type !== 'user') return;
    let active = true;
    setError('');
    api<DriverProfile>('/driver/profile')
      .then(result => { if (active) setProfile(result); })
      .catch(() => { if (active) setError('Unable to load your driver profile.'); });
    return () => { active = false; };
  }, [account?.id, account?.type, api]));

  if (account?.type !== 'user') return <Redirect href="/account" />;

  return <Screen>
    <Stack.Screen options={{ title: 'Driver profile' }} />
    <Hero eyebrow="Driver profile" title={profile?.name || account.name} subtitle={profile ? `@${profile.username} · Class ${profile.driver_class}` : undefined} />
    {profile?.image_url ? <Image source={{ uri: profile.image_url }} accessibilityLabel="Profile photo" style={{ width: 72, height: 72, borderRadius: 36 }} /> : null}
    {!profile && !error ? <Loading /> : null}
    {error ? <Text style={ui.body} accessibilityRole="alert">{error}</Text> : null}
    <Card>
      <Text style={ui.title}>Community</Text>
      {profile ? <Text style={ui.body}>{profile.connections} {profile.connections === 1 ? 'connection' : 'connections'}</Text> : null}
      <Button title="Open Community" onPress={() => router.push('/(tabs)/community')} />
    </Card>
    <Card>
      <Text style={ui.title}>Account &amp; security</Text>
      <Text style={ui.body}>{account.email}</Text>
      <Button title="Manage account" onPress={() => router.push('/account')} />
    </Card>
  </Screen>;
}
