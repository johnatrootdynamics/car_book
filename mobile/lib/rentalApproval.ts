import { Alert } from 'react-native';

import { eventDate } from '@/lib/format';

export function confirmRentalReopening(error: unknown, approve: (dates: string[]) => void) {
  if (!(error instanceof Error) || !('code' in error) || error.code !== 'rental_dates_closed' || !('details' in error)) {
    return false;
  }
  const details = error.details as { closed_dates?: unknown } | undefined;
  if (!Array.isArray(details?.closed_dates)) return false;
  const dates = details.closed_dates.filter((day): day is string => typeof day === 'string');
  if (!dates.length) return false;
  const preview = dates.slice(0, 4).map(eventDate).join('\n');
  const more = dates.length > 4 ? `\nAnd ${dates.length - 4} more` : '';
  Alert.alert(
    dates.length === 1 ? 'This date is closed' : `${dates.length} dates are closed`,
    `${preview}${more}\n\nReopen these dates to save the new slots?`,
    [{ text: 'Keep editing', style: 'cancel' }, { text: 'Reopen and save', onPress: () => approve(dates) }],
  );
  return true;
}
