'use client'

import Link, { useLinkStatus } from 'next/link'
import { useState, type ComponentProps } from 'react'
import { Loader2 } from 'lucide-react'

function NavigationContent({ label, children }: { label: string; children: ComponentProps<typeof Link>['children'] }) {
  const { pending } = useLinkStatus()
  return (
    <>
      <span className={`inline-flex items-center gap-1.5 ${pending ? 'invisible' : ''}`}>{children}</span>
      {pending && <span role="status" className="absolute inset-0 flex items-center justify-center">
        <Loader2 aria-hidden="true" className="h-4 w-4 animate-spin" />
        <span className="sr-only">{label}</span>
      </span>}
    </>
  )
}

export function WorkspaceLink({ children, feedback, prefetchMode = 'none', ...props }: Omit<ComponentProps<typeof Link>, 'prefetch'> & {
  feedback: string
  prefetchMode?: 'none' | 'intent' | 'eager'
}) {
  const [prefetch, setPrefetch] = useState(false)
  return (
    <Link {...props} prefetch={prefetchMode === 'eager' || prefetch}
      onMouseEnter={() => { if (prefetchMode === 'intent') setPrefetch(true) }}
      onFocus={() => { if (prefetchMode === 'intent') setPrefetch(true) }}>
      <NavigationContent label={feedback}>{children}</NavigationContent>
    </Link>
  )
}
