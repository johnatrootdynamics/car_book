import { requireOptionalNativeModule } from 'expo-modules-core';
import * as WebBrowser from 'expo-web-browser';
import { AppState, Platform } from 'react-native';

import { API_URL } from './config';

type PayPalSession = {
  client_id: string;
  merchant_id: string;
  mode: 'live' | 'test';
  order_id: string;
  return_url: string;
};

export type PaymentCheckout = {
  checkout_url?: string | null;
  return_url?: string;
  paypal?: PayPalSession | null;
};

type NativeResult = { status: 'approved' | 'canceled' | 'pending' | 'unavailable'; orderId?: string };
type NativePayPal = {
  start(options: {
    clientId: string;
    merchantId: string;
    sandbox: boolean;
    orderId: string;
    returnUrl: string;
    cancelUrl: string;
    fallbackUrl: string;
    email?: string;
  }): Promise<NativeResult>;
  handleReturn(url: string): Promise<boolean>;
  leave(): Promise<void>;
};

const callbackOrigin = 'https://www.trackops.tech';
const nativePayPal = API_URL === callbackOrigin && (Platform.OS === 'ios' || Platform.OS === 'android')
  ? requireOptionalNativeModule<NativePayPal>('TrackOpsPayPal')
  : null;
export const supportsPayPalAppSwitch = !!nativePayPal;

const callbackBase = '/api/v1/mobile/paypal-app';
const callbackPath = /^\/(driver|spectator|rental|rfid)\/[1-9]\d*\/[\w.-]{1,512}\/(return|cancel)$/;
let activePath: string | undefined;

function parsePayPalReturn(link: string) {
  try {
    const url = new URL(link);
    let path: string;
    if (url.origin === callbackOrigin && url.pathname.startsWith(`${callbackBase}/`)) {
      path = url.pathname.slice(callbackBase.length);
    } else if (url.protocol === 'trackops:' && url.hostname === 'paypal-app') {
      path = url.pathname;
    } else if (url.protocol === 'trackops:' && url.hostname === 'x-callback-url'
      && /^\/paypal-sdk\/paypal-checkout\/(success|cancel)$/.test(url.pathname)) {
      const state = url.searchParams.get('checkout');
      path = state ? `${state}/${url.pathname.endsWith('/cancel') ? 'cancel' : 'return'}` : '';
    } else {
      return;
    }
    if (callbackPath.test(path)) return { url, path };
  } catch {
    // Other app links pass through Expo Router unchanged.
  }
}

async function completePayPal(path: string, orderId?: string): Promise<string | null> {
  const endpoint = new URL(`${callbackBase}${path}`, callbackOrigin);
  if (orderId) endpoint.searchParams.set('token', orderId);
  const response = await fetch(endpoint.href, { headers: { Accept: 'application/json' } });
  if (!response.ok) throw new Error('Could not confirm the PayPal checkout.');
  const result: { return_url?: string } = await response.json();
  return result.return_url?.startsWith('trackops://') ? result.return_url : null;
}

export async function handlePayPalAppLink(link: string): Promise<string | null | undefined> {
  const callback = parsePayPalReturn(link);
  if (!callback) return undefined;
  const path = callback.path;
  const params = callback.url.searchParams;
  const payerId = params.get('PayerID');
  const token = params.get('token') || (payerId ? params.get('checkout_order') : null);
  const canceled = path.endsWith('/cancel');
  if (!canceled && !token && !payerId) return null;

  if (nativePayPal && path.replace(/\/(return|cancel)$/, '') === activePath) {
    if (await nativePayPal.handleReturn(link)) return null;
  }
  if (!canceled && !token) return null;
  return completePayPal(path, token || undefined);
}

export async function openPaymentCheckout(checkout: PaymentCheckout, buyerEmail?: string) {
  if (!checkout.checkout_url || !checkout.return_url) {
    throw new Error('The payment provider did not return a checkout link.');
  }
  const session = checkout.paypal;
  const parsed = session && parsePayPalReturn(session.return_url);
  if (nativePayPal && session && parsed && !activePath) {
    const native = nativePayPal;
    const path = parsed.path.replace(/\/return$/, '');
    activePath = path;
    const returnUrl = new URL(session.return_url);
    returnUrl.searchParams.set('checkout', path);
    returnUrl.searchParams.set('checkout_order', session.order_id);
    const cancelUrl = new URL(`${callbackBase}${path}/cancel`, callbackOrigin);
    cancelUrl.searchParams.set('checkout', path);
    let timer: ReturnType<typeof setTimeout> | undefined;
    let backgrounded = false;
    const subscription = AppState.addEventListener('change', state => {
      clearTimeout(timer);
      if (state === 'background') backgrounded = true;
      if (state === 'active' && backgrounded) {
        // A buyer can leave PayPal without approving or using its cancel link.
        timer = setTimeout(() => { void native.leave(); }, 2000);
      }
    });
    let result: NativeResult;
    try {
      result = await native.start({
        clientId: session.client_id,
        merchantId: session.merchant_id,
        sandbox: session.mode === 'test',
        orderId: session.order_id,
        returnUrl: returnUrl.href,
        cancelUrl: cancelUrl.href,
        fallbackUrl: Platform.OS === 'android' ? 'trackops' : `trackops://paypal-app${parsed.path}`,
        email: buyerEmail || undefined,
      });
    } catch {
      result = { status: 'unavailable' };
    } finally {
      clearTimeout(timer);
      subscription.remove();
      activePath = undefined;
    }
    if (result.status === 'approved') {
      if (result.orderId !== session.order_id) throw new Error('PayPal returned a different order.');
      await completePayPal(parsed.path, result.orderId);
      return 'success';
    }
    if (result.status === 'canceled') {
      await completePayPal(`${path}/cancel`);
      return 'canceled';
    }
    if (result.status === 'pending') return 'success';
  }
  const browser = await WebBrowser.openAuthSessionAsync(checkout.checkout_url, checkout.return_url);
  if (browser.type === 'success' && new URL(browser.url).searchParams.get('checkout_status') === 'canceled') {
    return 'canceled';
  }
  return browser.type;
}
