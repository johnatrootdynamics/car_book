import { Redirect, useLocalSearchParams } from 'expo-router';

export default function LegacyTicketsRoute() {
  const { eventId } = useLocalSearchParams<{ eventId?: string }>();
  return <Redirect href={eventId && /^\d+$/.test(eventId)
    ? { pathname: '/event/[id]', params: { id: eventId } }
    : '/(tabs)/events'} />;
}
