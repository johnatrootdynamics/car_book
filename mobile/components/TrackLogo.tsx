import { SymbolView } from 'expo-symbols';
import { useState } from 'react';
import { Image, StyleSheet, View } from 'react-native';

import { palette } from '@/lib/theme';

export function TrackLogo({ url, size = 36 }: { url?: string | null; size?: number }) {
  const [failedUrl, setFailedUrl] = useState<string>();
  const imageUrl = url && url !== failedUrl ? url : null;

  return <View style={[styles.badge, { width: size, height: size }, imageUrl && styles.withLogo]}>
    {imageUrl ? <Image
      key={imageUrl}
      source={{ uri: imageUrl }}
      style={{ width: size - 8, height: size - 8 }}
      resizeMode="contain"
      accessible={false}
      onError={() => setFailedUrl(imageUrl)}
    /> : <SymbolView
      name={{ ios: 'flag.checkered', android: 'flag_check', web: 'flag_check' }}
      size={size / 2}
      tintColor={palette.accent}
      accessible={false}
    />}
  </View>;
}

const styles = StyleSheet.create({
  badge: { alignItems: 'center', justifyContent: 'center', borderRadius: 9, backgroundColor: palette.accentSoft },
  withLogo: { backgroundColor: palette.ink },
});
