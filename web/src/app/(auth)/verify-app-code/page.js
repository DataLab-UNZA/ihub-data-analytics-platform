import { cookies } from 'next/headers';
import { redirect } from 'next/navigation';
import Link from 'next/link';
import AuthPage from '@/components/auth/AuthPage';
import FlashMessage from '@/components/auth/FlashMessage';
import OtpInput from '@/components/auth/OtpInput';
import SubmitLoader from '@/components/auth/SubmitLoader';
import Button from '@/components/ui/Button';
import { Field, Input } from '@/components/ui/Form';
import { STEP_COOKIE, readStep } from '@/lib/session';

export const metadata = {
  title: 'Two-step sign-in',
  description: 'Enter the code from your authenticator app to finish signing in.',
};

/** Sign-in, last step (ADR-031): the code from the authenticator app, or a recovery code. */
export default async function VerifyAppCodePage() {
  if (!readStep((await cookies()).get(STEP_COOKIE)?.value)) {
    redirect('/login');
  }
  return (
    <AuthPage title="Two-step sign-in" lead="Enter the 6-digit code from your authenticator app." headClassName="mb-20" tall>
      <form className="auth-form" action="/auth/second-step" method="post">
        <FlashMessage />
        <OtpInput autoSubmit />
        <SubmitLoader />
        <Button className="mt-12" type="submit">
          Verify &amp; continue
        </Button>
        <p className="auth-form__fine">The code changes every 30 seconds.</p>
      </form>
      <form className="auth-form" action="/auth/second-step" method="post">
        <Field id="recovery" label="Lost your phone? Use a recovery code" hint="One of the codes you saved when you set up two-step sign-in. Each works once.">
          <Input id="recovery" name="code" autoComplete="off" spellCheck={false} maxLength={20} required />
        </Field>
        <Button type="submit" variant="secondary" block>
          Use recovery code
        </Button>
        <p>
          <Link href="/login">Start again</Link>
        </p>
      </form>
    </AuthPage>
  );
}
