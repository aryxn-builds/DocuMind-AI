import { AuthChallenge } from '@/components/AuthChallenge'
import Link from 'next/link'
import { forgotPassword } from '../login/actions'
import { ArrowLeft } from 'lucide-react'
import { SubmitButton } from '@/components/SubmitButton'

export default async function ForgotPasswordPage({
  searchParams,
}: {
  searchParams: Promise<{ message?: string; error?: string }>
}) {
  const { message, error } = await searchParams

  return (
    <div className="flex min-h-screen w-full flex-col bg-zinc-50 dark:bg-zinc-950 text-zinc-900 dark:text-zinc-50 font-sans selection:bg-zinc-200 dark:selection:bg-zinc-800">
      {/* Simple Header */}
      <header className="w-full p-6">
        <Link href="/login" className="inline-flex items-center gap-2 text-sm font-medium text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100 transition-colors">
          <ArrowLeft className="w-4 h-4" /> Back to sign in
        </Link>
      </header>

      <main className="flex-1 flex items-center justify-center p-6">
        <div className="w-full max-w-sm">
          <div className="mb-8 text-center flex flex-col items-center">
            <div className="w-12 h-12 bg-zinc-900 dark:bg-zinc-100 text-zinc-50 dark:text-zinc-900 rounded-xl flex items-center justify-center font-bold text-2xl leading-none mb-6 shadow-sm">
              D
            </div>
            <h1 className="text-2xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-100 mb-2">
              Reset password
            </h1>
            <p className="text-sm text-zinc-600 dark:text-zinc-400">
              Enter your email to receive a reset link
            </p>
          </div>

          <div className="rounded-2xl border border-zinc-200 dark:border-zinc-800/60 bg-white/50 dark:bg-zinc-900/50 p-6 sm:p-8 backdrop-blur-sm shadow-xl shadow-zinc-200/20 dark:shadow-black/40">
            {error === 'expired' && <p role="alert">This reset link is invalid or expired.</p>}
            {error === 'captcha' && <p role="alert">Complete the verification challenge and try again.</p>}
            {error === 'invalid' && <p role="alert">Enter a valid email address and try again.</p>}
            {error === 'rate-limit' && <p role="alert">Too many attempts. Wait a few minutes, then try again.</p>}
            {error === 'unavailable' && <p role="alert">Password recovery is currently unavailable. Try again later.</p>}
            <form action={forgotPassword} className="flex flex-col gap-5">
              <div className="flex flex-col gap-2">
                <label
                  htmlFor="email"
                  className="text-sm font-medium text-zinc-900 dark:text-zinc-200"
                >
                  Email
                </label>
                <input
                  id="email"
                  name="email"
                  type="email"
                  autoComplete="email"
                  required
                  className="w-full rounded-lg border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-950 px-3 py-2.5 text-sm placeholder:text-zinc-400 focus:border-zinc-900 focus:ring-1 focus:ring-zinc-900 focus:outline-none dark:focus:border-zinc-100 dark:focus:ring-zinc-100 transition-colors"
                />
              </div>

              {message === 'requested' && (
                <div role="status" className="rounded-lg bg-blue-50 dark:bg-blue-950/50 p-3 text-sm text-blue-800 dark:text-blue-200">
                  If password recovery is available for this address, a link may arrive by email. If no link arrives, check your address and spam folder, then try again later.
                </div>
              )}

              <AuthChallenge siteKey={process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY} />
              <SubmitButton loadingText="Sending link...">
                Send Reset Link
              </SubmitButton>
            </form>
          </div>
        </div>
      </main>
    </div>
  )
}
