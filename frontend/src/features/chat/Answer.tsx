import { useState } from 'react'
import type { Citation } from '@/api/sessions'
import { cn } from '@/lib/utils'

/** An answer whose [1] markers open the passage they refer to. */
export function Answer({ text, citations }: { text: string; citations: Citation[] }) {
  const [open, setOpen] = useState<number | null>(null)
  const shown = citations.find((c) => c.number === open)

  return (
    <div>
      <p className="leading-7 wrap-anywhere whitespace-pre-wrap text-neutral-900 dark:text-neutral-100">
        {text.split(/(\[\d+\])/).map((part, i) => {
          const number = /^\[(\d+)\]$/.exec(part)?.[1]
          const citation = number && citations.find((c) => c.number === Number(number))
          if (!citation) return part
          const active = citation.number === open
          return (
            <button
              key={i}
              type="button"
              aria-expanded={active}
              aria-label={`Source ${number}: ${citation.filename}`}
              onClick={() => setOpen(active ? null : citation.number)}
              className={cn(
                'mx-0.5 inline-flex h-5 min-w-5 cursor-pointer items-center justify-center rounded px-1 text-xs font-medium tabular-nums outline-offset-1 outline-sky-500 focus-visible:outline-2',
                active
                  ? 'bg-sky-600 text-white'
                  : 'bg-sky-100 text-sky-800 hover:bg-sky-200 dark:bg-sky-950 dark:text-sky-300 dark:hover:bg-sky-900',
              )}
            >
              {number}
            </button>
          )
        })}
      </p>
      {shown && (
        <figure className="mt-3 rounded-xl border border-neutral-200 p-4 text-sm dark:border-neutral-800">
          <figcaption className="font-medium wrap-anywhere text-neutral-900 dark:text-neutral-100">
            {shown.filename}
            {shown.page !== null && `, page ${shown.page}`}
          </figcaption>
          <blockquote className="mt-2 max-h-60 overflow-y-auto wrap-anywhere whitespace-pre-wrap">
            {shown.text}
          </blockquote>
        </figure>
      )}
    </div>
  )
}
