'use client'

import { memo, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

const plugins = [remarkGfm]

export const AssistantMarkdown = memo(function AssistantMarkdown({ content }: { content: string }) {
  const [copyStatus, setCopyStatus] = useState('')
  return (
    <>
      <ReactMarkdown remarkPlugins={plugins} skipHtml disallowedElements={['img']}
        components={{ table: ({ children }) => <div className="max-w-full overflow-x-auto"><table>{children}</table></div> }}>
        {content}
      </ReactMarkdown>
      <button type="button" className="mt-2 text-xs text-zinc-400 underline hover:text-white disabled:opacity-50"
        disabled={copyStatus === 'Copying…'} onClick={async () => {
          setCopyStatus('Copying…')
          try {
            await navigator.clipboard.writeText(content)
            setCopyStatus('Copied')
          } catch {
            setCopyStatus('Could not copy')
          }
        }}>
        {copyStatus || 'Copy answer'}
      </button>
    </>
  )
})
