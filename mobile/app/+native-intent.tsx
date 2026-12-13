import { handlePayPalAppLink } from '@/lib/payment-checkout';

export async function redirectSystemPath({ path }: { path: string; initial: boolean }) {
  try {
    const paymentReturn = await handlePayPalAppLink(path);
    return paymentReturn === undefined ? path : paymentReturn;
  } catch {
    return null;
  }
}
