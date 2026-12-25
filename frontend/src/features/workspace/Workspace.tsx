import { useState } from 'react'
import { Chat } from '@/features/chat/Chat'
import { Sources } from '@/features/sources/Sources'
import { useSources } from '@/features/sources/useSources'
import { cn } from '@/lib/utils'

interface WorkspaceProps {
  sessionId: string
  onChanged: () => void // the session may have a new title or position
}

/** One session: chat and documents side by side, or as two tabs on small screens. */
export function Workspace({ sessionId, onChanged }: WorkspaceProps) {
  const [tab, setTab] = useState<'chat' | 'documents'>('chat')
  const documents = useSources(sessionId, onChanged)

  return (
    <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
      <div className="flex shrink-0 gap-1 border-b border-neutral-200 p-2 lg:hidden dark:border-neutral-800">
        {(['chat', 'documents'] as const).map((name) => (
          <button
            key={name}
            type="button"
            aria-pressed={tab === name}
            onClick={() => setTab(name)}
            className={cn(
              'h-9 flex-1 cursor-pointer rounded-md text-sm font-medium outline-sky-500 focus-visible:outline-2',
              tab === name && 'bg-neutral-100 text-neutral-900 dark:bg-neutral-800 dark:text-neutral-100',
            )}
          >
            {name === 'chat' ? 'Chat' : 'Documents'}
          </button>
        ))}
      </div>
      <section aria-label="Chat" className={cn('min-h-0 min-w-0 flex-1 lg:flex', tab === 'chat' ? 'flex' : 'hidden')}>
        <Chat
          sessionId={sessionId}
          hasDocuments={documents.sources.some((s) => s.status === 'ready')}
          preparing={
            !documents.loaded ||
            documents.uploads.some((u) => !u.error) ||
            documents.sources.some((s) => s.status === 'uploaded' || s.status === 'processing')
          }
          onAddDocuments={() => setTab('documents')}
          onAnswered={onChanged}
        />
      </section>
      <section
        aria-label="Documents"
        className={cn(
          'min-h-0 flex-1 overflow-y-auto p-5 lg:block lg:w-80 lg:flex-none lg:border-l lg:border-neutral-200 dark:lg:border-neutral-800',
          tab !== 'documents' && 'hidden',
        )}
      >
        <h2 className="mb-4 text-sm font-medium text-neutral-900 dark:text-neutral-100">Documents</h2>
        <Sources state={documents} />
      </section>
    </div>
  )
}
