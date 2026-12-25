import type { Source } from '@/api/sources'
import { FileUpload } from '@/components/ui/file-upload'
import { SourceRow } from './SourceRow'
import type { useSources } from './useSources'

const STAGES: Record<string, string> = {
  downloading: 'Opening file',
  extracting: 'Reading text',
  chunking: 'Splitting into passages',
  embedding: 'Indexing',
}

function describe(s: Source) {
  switch (s.status) {
    case 'uploaded':
      return { state: 'busy', label: 'Waiting to be processed' } as const
    case 'processing':
      return {
        state: 'busy',
        label: STAGES[s.stage ?? ''] ?? 'Processing',
        percent: s.percent ?? 0,
      } as const
    case 'ready':
      return {
        state: 'ready',
        label: 'Ready',
        detail: `${s.chunk_count ?? 0} ${s.chunk_count === 1 ? 'passage' : 'passages'}`,
      } as const
    case 'failed':
      return {
        state: 'failed',
        label: 'Failed',
        detail: s.error ?? 'The document could not be processed',
      } as const
  }
}

/** The documents panel. The state lives in the workspace, because chat needs it too. */
export function Sources({ state }: { state: ReturnType<typeof useSources> }) {
  const { sources, uploads, offline, addFiles, dismiss } = state

  return (
    <>
      <FileUpload
        title="Add documents"
        hint="PDF, Word, text or Markdown"
        accept=".pdf,.docx,.txt,.md"
        onFiles={addFiles}
      />

      {offline && (
        <p role="alert" className="mt-6 text-sm text-red-700 dark:text-red-400">
          Can’t reach the server. Trying again…
        </p>
      )}

      {uploads.length + sources.length > 0 && (
          <ul className="mt-4">
            {uploads.map((u) => (
              <SourceRow
                key={u.id}
                name={u.name}
                size={u.size}
                state={u.error ? 'failed' : 'busy'}
                label={u.error ? 'Not uploaded' : 'Uploading'}
                percent={u.error ? null : u.percent}
                detail={u.error}
                onDismiss={u.error ? () => dismiss(u.id) : undefined}
              />
            ))}
            {sources.map((s) => (
              <SourceRow key={s.source_id} name={s.filename} size={s.size_bytes} {...describe(s)} />
            ))}
          </ul>
      )}
    </>
  )
}
