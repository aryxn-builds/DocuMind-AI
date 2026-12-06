import Link from 'next/link'
import { resendVerification } from '../login/actions'
import { AuthChallenge } from '@/components/AuthChallenge'
import { SubmitButton } from '@/components/SubmitButton'
import { signupAvailable } from '@/utils/supabase/email-auth'

export default async function VerifyEmailPage({ searchParams }: {
  searchParams: Promise<{ error?: string; message?: string }>
}) {
  const { error, message } = await searchParams
  return (
    <main className="mx-auto flex min-h-screen max-w-sm flex-col justify-center gap-5 p-6">
      <h1 className="text-2xl font-semibold">Resend verification email</h1>
      {error === 'expired' && <p role="alert">This verification link is invalid or expired.</p>}
      {error === 'invalid' && <p role="alert">Enter a valid email and complete the verification challenge.</p>}
      {error === 'captcha' && <p role="alert">Complete the verification challenge and try again.</p>}
      {error === 'rate-limit' && <p role="alert">Too many attempts. Wait a few minutes, then try again.</p>}
      {error === 'unavailable' && <p role="alert">Verification email is currently unavailable. Try again later.</p>}
      {message === 'requested' && <p role="status">If verification is pending, a link may arrive by email. If no link arrives, check your address and spam folder, then try again later.</p>}
      {signupAvailable ? (
        <form action={resendVerification} className="flex flex-col gap-4">
          <label className="flex flex-col gap-2">Email
            <input className="rounded-md border border-zinc-400 p-2" name="email" type="email" required maxLength={254} autoComplete="email" />
          </label>
          <AuthChallenge siteKey={process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY} />
          <SubmitButton loadingText="Requesting link…">Resend link</SubmitButton>
        </form>
      ) : <p>Public email verification is currently unavailable.</p>}
      <Link className="underline" href="/login">Back to sign in</Link>
    </main>
  )
}
