import { DarkTheme, Stack, ThemeProvider } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { SafeAreaProvider } from 'react-native-safe-area-context';
import { palette } from '@/lib/theme';

import { AuthProvider } from '@/providers/AuthProvider';
import { NotificationsProvider } from '@/providers/NotificationsProvider';
import { NotificationBell } from '@/components/NotificationBell';

export default function RootLayout() {
  return (
    <SafeAreaProvider>
      <AuthProvider>
        <NotificationsProvider>
          <ThemeProvider value={{ ...DarkTheme, colors: { ...DarkTheme.colors, background: palette.canvas, card: palette.surface, text: palette.ink, border: palette.line, primary: palette.accent, notification: palette.accent } }}>
            <StatusBar style="light" />
            <Stack screenOptions={{ headerShadowVisible: false, headerBackTitle: 'Back', headerStyle: { backgroundColor: palette.canvas }, headerTintColor: palette.ink, contentStyle: { backgroundColor: palette.canvas }, headerRight: () => <NotificationBell /> }}>
              <Stack.Screen name="index" options={{ headerShown: false }} />
              <Stack.Screen name="login" options={{ headerShown: false }} />
              <Stack.Screen name="forgot-password" options={{ headerShown: false }} />
              <Stack.Screen name="change-password" options={{ headerShown: false }} />
              <Stack.Screen name="(tabs)" options={{ headerShown: false }} />
              <Stack.Screen name="notifications" options={{ title: 'Notifications', headerRight: () => null }} />
              <Stack.Screen name="event/[id]" options={{ title: 'Event details' }} />
              <Stack.Screen name="event/[id]/waiver" options={{ title: 'Sign waiver' }} />
              <Stack.Screen name="event/[id]/checkout" options={{ title: 'Driver ticket' }} />
              <Stack.Screen name="event/[id]/spectator-checkout" options={{ title: 'Spectator tickets' }} />
              <Stack.Screen name="private-rentals/index" options={{ title: 'Rental calendar' }} />
              <Stack.Screen name="private-rentals/checkout/[id]" options={{ title: 'Book private day' }} />
              <Stack.Screen name="private-rentals/invite/[token]" options={{ title: 'Private day invitation' }} />
              <Stack.Screen name="private-rentals/guests/[id]" options={{ title: 'Private day guests' }} />
              <Stack.Screen name="event-tools/[id]/[action]" options={{ title: 'Event operations' }} />
              <Stack.Screen name="event-planning/new" options={{ title: 'Create event' }} />
              <Stack.Screen name="event-planning/rentals" options={{ title: 'Private day availability' }} />
              <Stack.Screen name="event-planning/rental-booking/[id]" options={{ title: 'Private day booking' }} />
              <Stack.Screen name="run/[id]" options={{ title: 'Run details' }} />
              <Stack.Screen name="car/[id]" options={{ title: 'Garage' }} />
              <Stack.Screen name="rfid" options={{ title: 'RFID tags' }} />
              <Stack.Screen name="account" options={{ title: 'Account & security' }} />
              <Stack.Screen name="inspection/[id]" options={{ title: 'Vehicle inspection' }} />
              <Stack.Screen name="staff/people" options={{ title: 'People' }} />
              <Stack.Screen name="staff/driver/[id]" options={{ title: 'Driver profile' }} />
              <Stack.Screen name="staff/orders" options={{ title: 'Orders' }} />
              <Stack.Screen name="staff/order/[kind]/[id]" options={{ title: 'Order details' }} />
              <Stack.Screen name="staff/hardware" options={{ title: 'Scanners & cameras' }} />
              <Stack.Screen name="staff/settings" options={{ title: 'Track settings' }} />
              <Stack.Screen name="coupons" options={{ title: 'Coupons' }} />
              <Stack.Screen name="admin/rfid" options={{ title: 'RFID fulfillment' }} />
            </Stack>
          </ThemeProvider>
        </NotificationsProvider>
      </AuthProvider>
    </SafeAreaProvider>
  );
}
