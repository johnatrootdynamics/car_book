import { SymbolView } from 'expo-symbols';
import { Pressable, StyleSheet, Text, View, useWindowDimensions } from 'react-native';

import { TrackLogo } from '@/components/TrackLogo';
import { Card, Empty, SectionTitle } from '@/components/ui';
import { palette } from '@/lib/theme';
import type { RentalSlot } from '@/lib/types';

type RentalTrack = RentalSlot['track'];

export function RentalTrackList({ rentals, onSelect }: {
  rentals: RentalSlot[];
  onSelect: (track: RentalTrack) => void;
}) {
  const { fontScale } = useWindowDimensions();
  const tracks = [...new Map(rentals.map(slot => [slot.track.id, slot.track])).values()]
    .sort((first, second) => first.name.localeCompare(second.name));

  if (!tracks.length) return <Empty title="No open private days" detail="Tracks will appear here as they publish rental dates." />;

  return <View style={styles.section}>
    <SectionTitle title="Choose a track" />
    <View style={styles.grid}>
      {tracks.map(track => <Pressable
        key={track.id}
        accessibilityRole="button"
        accessibilityLabel={track.name}
        accessibilityHint="Opens the rental calendar"
        onPress={() => onSelect(track)}
        style={({ pressed }) => [styles.tileSlot, fontScale >= 1.5 && styles.wideTileSlot, pressed && styles.pressed]}
      >
        <Card style={styles.trackTile}>
          <View style={styles.tileTop}>
            <TrackLogo url={track.logo_url} />
            <SymbolView name={{ ios: 'chevron.right', android: 'chevron_right', web: 'chevron_right' }} size={13} tintColor={palette.muted} accessible={false} />
          </View>
          <Text style={styles.name}>{track.name}</Text>
        </Card>
      </Pressable>)}
    </View>
  </View>;
}

const styles = StyleSheet.create({
  section: { gap: 10 },
  grid: { flexDirection: 'row', flexWrap: 'wrap', rowGap: 10, marginHorizontal: -5 },
  tileSlot: { width: '50%', paddingHorizontal: 5 },
  wideTileSlot: { width: '100%' },
  trackTile: { flex: 1, minHeight: 112, padding: 13, borderRadius: 12, justifyContent: 'space-between', gap: 10 },
  tileTop: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  name: { color: palette.ink, fontSize: 16, fontWeight: '800' },
  pressed: { opacity: .72 },
});
