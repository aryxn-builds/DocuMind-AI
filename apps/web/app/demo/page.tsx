import Link from 'next/link'
import { PublicDemo } from '@/components/PublicDemo'

export const metadata = { title: 'Preset document demo | DocuMind AI' }

export default function DemoPage() {
  return (
    <main className="mx-auto min-h-screen max-w-4xl space-y-6 px-6 py-10">
      <Link href="/" className="text-sm underline">Back to DocuMind AI</Link>
      <h1 className="text-3xl font-bold tracking-tight">Preset document demo</h1>
      <PublicDemo />
    </main>
  )
}
