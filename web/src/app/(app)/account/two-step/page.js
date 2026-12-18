import { cookies } from 'next/headers';
import { redirect } from 'next/navigation';
import Link from 'next/link';
import PageHeader from '@/components/layout/PageHeader';
import OtpInput from '@/components/auth/OtpInput';
import Card, { CardHeader } from '@/components/ui/Card';
import { apiSend } from '@/lib/api';
import { FLASH_COOKIE, readFlash } from '@/lib/session';

export const metadata = {
  title: 'Set up two-step sign-in',
  description: 'Add an authenticator app to your iHub account.',
};

/** The QR code from the API (an SVG made by the server, never by the browser) as an image. */
function qrSource(svg) {
  return `data:image/svg+xml;base64,${Buffer.from(svg, 'utf8').toString('base64')}`;
}

/**
 * Two-step set-up (ADR-031): scan the QR code (or type the key), then enter the app's first
 * code. The key stays the same for 15 minutes, so reloading the page is harmless.
 */
export default async function TwoStepSetupPage() {
  const flash = readFlash((await cookies()).get(FLASH_COOKIE)?.value);
  const result = await apiSend('POST', '/api/auth/me/second-factor/setup');
  if (result.status === 401) {
    redirect('/login?next=/account/two-step');
  }
  if (result.status === 409) {
    redirect('/account#two-step'); // already on
  }
  return (
    <>
      <PageHeader title="Set up two-step sign-in" filters={false} />
      {flash && (
        <p className="notice notice--error mb-24" role="alert">
          {flash.message}
        </p>
      )}
      {result.ok ? (
        <Card aria-labelledby="two-step-scan">
          <CardHeader
            id="two-step-scan"
            title="1. Scan this code with an authenticator app"
            subtitle="Google Authenticator, Microsoft Authenticator, 1Password or any app that supports TOTP codes."
          />
          {/* eslint-disable-next-line @next/next/no-img-element -- a data: URL; next/image adds nothing here */}
          <img src={qrSource(result.data.qr_svg)} alt="QR code for your authenticator app" width={200} height={200} />
          <p className="mt-12">
            Can&apos;t scan it? Enter this key in the app instead: <code style={{ overflowWrap: 'anywhere' }}>{result.data.secret}</code>
          </p>
          <form className="stack stack--md mt-24" action="/account-actions/two-step/confirm" method="post">
            <h2 className="card__title">2. Enter the 6-digit code the app shows</h2>
            <OtpInput autoSubmit />
            <p>Every other browser you are signed in on is then signed out.</p>
            <button className="btn" type="submit">
              Turn on two-step sign-in
            </button>
          </form>
          <p className="mt-12">
            <Link href="/account">Cancel</Link>
          </p>
        </Card>
      ) : (
        <p className="notice notice--error" role="alert">
          {result.data?.detail ?? 'Two-step sign-in could not be set up. Try again shortly.'}
        </p>
      )}
    </>
  );
}
