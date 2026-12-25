import { IconArrowUp, IconPlayerStopFilled } from '@tabler/icons-react'
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { errorMessage } from '@/api/client'
import { ask, listMessages, type Message } from '@/api/sessions'
import { FormMessage } from '@/components/FormMessage'
import { Button } from '@/components/ui/button'
import { Answer } from './Answer'

interface ChatProps {
  sessionId: string
  hasDocuments: boolean // at least one is ready
  preparing: boolean // some are still uploading or processing
  onAddDocuments: () => void // phones: switch to the documents tab
  onAnswered: () => void
}

export function Chat({ sessionId, hasDocuments, preparing, onAddDocuments, onAnswered }: ChatProps) {
  const [messages, setMessages] = useState<Message[] | null>(null)
  const [draft, setDraft] = useState('')
  const [pending, setPending] = useState<{ question: string; answer: string } | null>(null)
  const [error, setError] = useState('')
  const abort = useRef<AbortController | null>(null)
  const scroller = useRef<HTMLDivElement>(null)

  useEffect(() => {
    let stopped = false
    listMessages(sessionId).then(
      (loaded) => !stopped && setMessages(loaded),
      (e) => !stopped && setError(errorMessage(e)),
    )
    return () => {
      stopped = true
      abort.current?.abort()
    }
  }, [sessionId])

  // Jump down for a new question or a loaded chat; while the answer grows,
  // follow it only if the reader is still at the bottom.
  const question = pending?.question
  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight })
  }, [messages, question])
  useEffect(() => {
    const el = scroller.current
    if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 120) el.scrollTo({ top: el.scrollHeight })
  }, [pending?.answer])

  const text = draft.trim()
  const canSend = hasDocuments && !pending && messages !== null && text !== ''

  async function send() {
    if (!canSend) return
    const controller = new AbortController()
    abort.current = controller
    setDraft('')
    setError('')
    setPending({ question: text, answer: '' })
    try {
      const message = await ask(
        sessionId,
        text,
        (piece) => setPending((p) => p && { ...p, answer: p.answer + piece }),
        controller.signal,
      )
      const asked: Message = { id: `${message.id}-question`, role: 'user', content: text, citations: [] }
      setMessages((all) => [...(all ?? []), asked, message])
      onAnswered()
    } catch (e) {
      // Nothing was saved, so give the question back.
      setDraft((current) => current || text)
      if (!controller.signal.aborted) setError(errorMessage(e))
    }
    setPending(null)
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    // isComposing: Enter also confirms a word in Japanese, Chinese or Korean input.
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault()
      void send()
    }
  }

  const empty = messages?.length === 0 && !pending

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div ref={scroller} className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto flex min-h-full max-w-2xl flex-col gap-8 px-5 py-8">
          {empty && (
            <div className="my-auto text-center">
              <h1 className="text-2xl font-semibold tracking-tight text-balance text-neutral-900 dark:text-neutral-50">
                {hasDocuments
                  ? 'Ask about your documents'
                  : preparing
                    ? 'Preparing your documents'
                    : 'Add a document to start'}
              </h1>
              <p className="mt-2 text-pretty">
                {hasDocuments
                  ? 'Answers come only from what you added, with links to the source.'
                  : preparing
                    ? 'You can ask questions as soon as one is ready.'
                    : 'Then ask questions about it here.'}
              </p>
              {!hasDocuments && !preparing && (
                <Button className="mt-6 lg:hidden" onClick={onAddDocuments}>
                  Add documents
                </Button>
              )}
            </div>
          )}
          {messages?.map((m) =>
            m.role === 'user' ? (
              <Question key={m.id} text={m.content} />
            ) : (
              <Answer key={m.id} text={m.content} citations={m.citations} />
            ),
          )}
          {pending && (
            <>
              <Question text={pending.question} />
              {pending.answer ? (
                <Answer text={pending.answer} citations={[]} />
              ) : (
                <p role="status" className="animate-pulse">
                  Searching your documents…
                </p>
              )}
            </>
          )}
        </div>
      </div>

      <form
        onSubmit={(e: FormEvent) => {
          e.preventDefault()
          void send()
        }}
        className="mx-auto w-full max-w-2xl px-5 pb-5"
      >
        <FormMessage error={error} />
        <div className="mt-2 flex items-end gap-2 rounded-2xl border border-neutral-300 bg-white p-2 focus-within:border-sky-500 dark:border-neutral-700 dark:bg-neutral-900">
          <textarea
            aria-label="Your question"
            placeholder={hasDocuments ? 'Ask a question' : 'Waiting for a document'}
            value={draft}
            rows={1}
            maxLength={4000}
            disabled={!hasDocuments}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={onKeyDown}
            className="field-sizing-content max-h-40 flex-1 resize-none bg-transparent px-2 py-1.5 text-base text-neutral-900 outline-none placeholder:text-neutral-500 sm:text-sm/6 dark:text-neutral-100"
          />
          {pending ? (
            // The keys matter: if React reused this element as the submit button,
            // the click on Stop would go on to submit the form.
            <Button key="stop" aria-label="Stop" className="size-9 p-0" onClick={() => abort.current?.abort()}>
              <IconPlayerStopFilled className="size-4" />
            </Button>
          ) : (
            <Button key="send" type="submit" aria-label="Send" disabled={!canSend} className="size-9 p-0">
              <IconArrowUp className="size-4" />
            </Button>
          )}
        </div>
      </form>
    </div>
  )
}

function Question({ text }: { text: string }) {
  return (
    <p className="max-w-[85%] self-end rounded-2xl bg-neutral-100 px-4 py-2.5 wrap-anywhere whitespace-pre-wrap text-neutral-900 dark:bg-neutral-800 dark:text-neutral-100">
      {text}
    </p>
  )
}
