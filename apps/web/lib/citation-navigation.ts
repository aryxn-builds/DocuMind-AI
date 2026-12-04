export type Citation = {
  document_id: string
  chunk_id: string
  page_number?: number | null
  relevance_score: number
  filename?: string
}

export function physicalPage(value: unknown): number | null {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0 ? value : null
}

export function citationPage(citation: Citation, documentId: string, pageCount: number | null): number | null {
  const page = physicalPage(citation.page_number)
  return citation.document_id === documentId && page !== null && pageCount !== null && page <= pageCount
    ? page
    : null
}
