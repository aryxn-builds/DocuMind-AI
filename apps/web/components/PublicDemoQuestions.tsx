'use client'

import { useState, type ReactNode } from 'react'

export function PublicDemoQuestions({ entries }: { entries: { id: string; label: string; answer: ReactNode }[] }) {
  const [selected, setSelected] = useState<string>()
  return (
    <>
      <div role="group" aria-label="Demo questions" className="flex flex-wrap gap-2">
        {entries.map(({ id, label }) => (
          <button key={id} type="button" aria-pressed={id === selected} onClick={() => setSelected(id)}
            className="rounded-md border border-zinc-300 px-3 py-2 text-sm aria-pressed:bg-zinc-200 dark:border-zinc-700 dark:aria-pressed:bg-zinc-800"
          >{label}</button>
        ))}
      </div>
      <div aria-live="polite">{entries.find(({ id }) => id === selected)?.answer}</div>
    </>
  )
}
