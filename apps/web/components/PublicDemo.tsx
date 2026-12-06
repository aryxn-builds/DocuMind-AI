import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import corpus from '@/lib/demo-corpus.json'
import { PublicDemoQuestions } from './PublicDemoQuestions'

const pdf = '/demo/harbor-garden.pdf'
const questions = [
  { id: 'schedule', label: 'What is the trial schedule?', page: 1 },
  { id: 'supplies', label: 'What supplies does the trial use?', page: 2 },
  { id: 'cost', label: 'What is the trial budget?', page: null },
] as const

function renderAnswer({ label, page: pageNumber }: typeof questions[number]) {
  const page = pageNumber === null ? null : corpus.pages[pageNumber - 1]
  const markdown = page ? [
    `### ${page.heading}`,
    '',
    '| Item | Value |',
    '| --- | --- |',
    ...page.facts.map(([name, value]) => `| ${name} | ${value} |`),
  ].join('\n') : 'The demo document does not specify a budget.'

  return (
    <article aria-label="Preset demonstration answer" className="space-y-4 rounded-md bg-zinc-100 p-4 dark:bg-zinc-900">
      <p className="text-sm text-zinc-600 dark:text-zinc-400">Preset demonstration answer · No live AI generation</p>
      <p className="text-sm font-medium">{label}</p>
      <div className="prose prose-sm max-w-none dark:prose-invert">
        <ReactMarkdown remarkPlugins={[remarkGfm]}>{markdown}</ReactMarkdown>
      </div>
      {pageNumber !== null && (
        <a className="text-sm underline" href={`${pdf}#page=${pageNumber}`} target="_blank" rel="noreferrer">
          Source · {corpus.title}, page {pageNumber}
        </a>
      )}
    </article>
  )
}

export function PublicDemo() {
  const entries = questions.map((question) => ({ id: question.id, label: question.label, answer: renderAnswer(question) }))
  return (
    <section aria-labelledby="demo-title" className="space-y-6 rounded-lg border border-zinc-200 p-5 dark:border-zinc-800">
      <header className="space-y-2">
        <h2 id="demo-title" className="text-xl font-semibold">{corpus.title}</h2>
        <p className="text-sm text-zinc-600 dark:text-zinc-400">
          Explore the synthetic document with preset answers prepared from its pages.
        </p>
        <a className="text-sm underline" href={pdf} target="_blank" rel="noreferrer">Open sample PDF</a>
      </header>
      <PublicDemoQuestions entries={entries} />
    </section>
  )
}
