# Track Ops mobile

Expo SDK 57 application for iOS and Android. It uses the existing Track Ops accounts and data through `/api/v1/mobile`.

## Included in the first slice

- Unified driver/staff/vendor/admin sign-in
- Forced temporary-password replacement and secure refresh-token storage
- Driver dashboard, upcoming events, tickets, Wallet links, and garage
- Native driver community with connection-only feeds, photo posts, comments, requests, and live people search
- Native Community reporting, blocking, text safety screening, and enterprise moderation workflow
- In-app account deletion for drivers, staff, vendors, and enterprise admins
- Role-aware track employee home and event schedule
- Continuous QR scanner with manual name/email/code lookup
- Same-track and confirmed-payment enforcement before admission
- Clear already-used ticket warning
- Native RFID tag ordering, payment, fulfillment, activation, and scanner pairing
- RFID entrance/exit monitoring with event, ticket, and inspection eligibility checks

## Run

```sh
npm install
npx expo start --dev-client
```

The production API defaults to `https://www.trackops.tech`. For a different environment:

```sh
EXPO_PUBLIC_API_URL=https://example.com npx expo start
```

### iPhone Simulator

Install Xcode from the Mac App Store and add an iOS Simulator runtime in Xcode. Then create and run the local development build:

```sh
npx expo run:ios
```

For an EAS-hosted simulator build, use:

```sh
npx eas-cli build --platform ios --profile development
```

## Build

The iOS bundle identifier is `tech.trackops` and the Android package is `com.rootdynamics.trackops`. Configure an Expo account, then run:

```sh
npx eas-cli build --platform all
```

Store signing, Apple/Google developer accounts, privacy disclosures, screenshots, and store listings are deployment credentials/content and are intentionally not committed.

### PayPal App Switch

The app uses the PayPal Mobile SDK with the track’s configured PayPal account for tickets and rentals, and with the enterprise PayPal account for RFID orders. Checkout uses PayPal’s browser flow when App Switch is unavailable. The same Track Ops order is used throughout checkout.

- For iOS, the API serves the association file at `https://www.trackops.tech/.well-known/apple-app-site-association` for both Track Ops bundle IDs.
- For verified Android App Links, set `ANDROID_APP_LINK_SHA256_FINGERPRINTS` on the server to the SHA-256 fingerprints of the certificates that sign the builds you distribute. For Google Play builds, use the Play App Signing certificate.
- Test on a physical device with PayPal’s sandbox app and a sandbox buyer account matching the email used for checkout. Verify approval, cancellation, and the browser fallback. Ask your PayPal account team to enable App Switch for each merchant that will use it in production.

## App Store configuration

Public review links are available at `/privacy`, `/terms`, `/community-guidelines`, and `/support`. Set `SUPPORT_EMAIL` on the server to the monitored support address shown on those pages.

Sign in with Apple account deletion revokes the provider token when these server values are configured:

```env
APPLE_SIGN_IN_CLIENT_ID=com.rootdynamics.trackops
APPLE_SIGN_IN_ADDITIONAL_CLIENT_IDS=tech.trackops
APPLE_SIGN_IN_TEAM_ID=YOUR_TEAM_ID
APPLE_SIGN_IN_KEY_ID=YOUR_KEY_ID
APPLE_SIGN_IN_PRIVATE_KEY="-----BEGIN PRIVATE KEY-----\n...\n-----END PRIVATE KEY-----"
```

Run the App Review safety tests and native checks before uploading a release:

```sh
python -m unittest discover -s tests -p 'test_app_review_safety.py' -v
cd mobile
npx tsc --noEmit
npx expo export --platform ios
```
