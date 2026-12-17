import { cookies } from 'next/headers';
import Link from 'next/link';
import PageHeader from '@/components/layout/PageHeader';
import Card, { CardHeader } from '@/components/ui/Card';
import { RECOVERY_COOKIE, readRecoveryCodes } from '@/lib/session';

export const metadata = {
  title: 'Recovery codes',
  description: 'One-time codes for signing in without your phone.',
};

/**
 * The recovery codes, shown once (ADR-031). They come from a short-lived cookie limited to
 * this page; the server keeps only their hashes, so they cannot be shown again.
 */
export default async function RecoveryCodesPage() {
  const codes = readRecoveryCodes((await cookies()).get(RECOVERY_COOKIE)?.value);
  return (
    <>
      <PageHeader title="Two-step sign-in is on" filters={false} />
      <Card aria-labelledby="recovery-title">
        <CardHeader
          id="recovery-title"
          title="Save your recovery codes"
          subtitle="If you lose your phone, each code signs you in once. They are shown only now."
        />
        {codes.length ? (
          <ul className="stack stack--sm">
            {codes.map((code) => (
              <li key={code}>
                <code>{code}</code>
              </li>
            ))}
          </ul>
        ) : (
          <p className="notice" role="status">
            The codes are no longer shown. If you did not save them, turn two-step sign-in off and on again for new ones.
          </p>
        )}
        <p className="mt-24">
          <Link className="btn" href="/account">
            I have saved them
          </Link>
        </p>
      </Card>
    </>
  );
}
