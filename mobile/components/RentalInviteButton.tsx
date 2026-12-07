import { Alert, Share } from 'react-native';

import { Button } from '@/components/ui';

export function RentalInviteButton({ url }: { url: string }) {
  async function share() {
    try {
      await Share.share({ message: `Join my private track day on Track Ops. Your driver entry is included.\n${url}` });
    } catch {
      Alert.alert('Couldn’t open sharing', 'Try sharing the invitation again.');
    }
  }
  return <Button title="Share invite link" tone="secondary" onPress={share} />;
}
