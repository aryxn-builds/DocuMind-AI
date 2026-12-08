'use client'

import { useFormStatus } from 'react-dom'
import { Loader2, LogOut } from 'lucide-react'

export function SignOutButton() {
  const { pending } = useFormStatus()
  return (
    <button type="submit" aria-label="Sign out" disabled={pending} aria-busy={pending}
      className="flex items-center gap-1.5 text-sm font-medium text-zinc-600 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100 transition-colors disabled:opacity-60">
      {pending ? <Loader2 className="w-4 h-4 animate-spin" /> : <LogOut className="w-4 h-4" />}
      <span className="hidden sm:inline">{pending ? 'Signing out…' : 'Sign out'}</span>
    </button>
  )
}
