import type { SupabaseClient } from '@supabase/supabase-js'

const pageSize = 20
const visibleStatuses = ['pending', 'queued', 'processing', 'retrying', 'ready', 'failed', 'cancelled']

export type LibraryDocument = {
  id: string
  original_filename: string
  file_size_bytes: number
  status: string
  created_at: string
}

export type LibraryPage = { documents: LibraryDocument[]; hasMore: boolean }

export async function readLibraryPage(
  supabase: SupabaseClient,
  ownerId: string,
  page: number,
  signal?: AbortSignal,
): Promise<LibraryPage> {
  const start = page * pageSize
  const deadline = AbortSignal.timeout(5_000)
  const { data, error } = await supabase
    .from('documents')
    .select('id,original_filename,file_size_bytes,status,created_at')
    .eq('user_id', ownerId)
    .in('status', visibleStatuses)
    .order('created_at', { ascending: false })
    .order('id', { ascending: false })
    .range(start, start + pageSize)
    .abortSignal(signal ? AbortSignal.any([signal, deadline]) : deadline)

  if (error || !data) throw new Error('Could not load your documents. Try again.')
  return { documents: data.slice(0, pageSize), hasMore: data.length > pageSize }
}
