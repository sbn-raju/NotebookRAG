import { IconAlertCircle, IconCircleCheck, IconFileText, IconX } from '@tabler/icons-react'
import { motion } from 'motion/react'

interface SourceRowProps {
  name: string
  size: number
  label: string
  state: 'busy' | 'ready' | 'failed'
  percent?: number | null // shows a progress bar when set
  detail?: string
  onDismiss?: () => void
}

function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

export function SourceRow({ name, size, label, state, percent, detail, onDismiss }: SourceRowProps) {
  return (
    <motion.li
      layout="position"
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      className="flex gap-3 border-b border-neutral-200 py-4 last:border-0 dark:border-neutral-800"
    >
      <IconFileText aria-hidden className="mt-0.5 size-5 shrink-0 text-neutral-400 dark:text-neutral-500" />
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-medium text-neutral-900 dark:text-neutral-100" title={name}>
          {name}
        </p>
        <p className="mt-1 flex items-center gap-1.5 text-sm">
          {state === 'ready' && (
            <IconCircleCheck aria-hidden className="size-4 text-emerald-600 dark:text-emerald-400" />
          )}
          {state === 'failed' && (
            <IconAlertCircle aria-hidden className="size-4 text-red-600 dark:text-red-400" />
          )}
          <span role="status">{label}</span>
          <span>
            ({formatSize(size)}
            {state !== 'failed' && detail && `, ${detail}`})
          </span>
        </p>
        {state === 'failed' && detail && (
          <p className="mt-1 text-sm text-red-700 dark:text-red-400">{detail}</p>
        )}
        {percent != null && (
          <div
            role="progressbar"
            aria-label={`${label}: ${name}`}
            aria-valuenow={percent}
            aria-valuemin={0}
            aria-valuemax={100}
            className="mt-3 h-1 overflow-hidden rounded-full bg-neutral-200 dark:bg-neutral-800"
          >
            <div
              className="h-full rounded-full bg-sky-500 transition-[width] duration-500"
              style={{ width: `${percent}%` }}
            />
          </div>
        )}
      </div>
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          aria-label={`Dismiss ${name}`}
          className="-m-1 h-fit cursor-pointer rounded-md p-1.5 outline-sky-500 hover:bg-neutral-100 focus-visible:outline-2 dark:hover:bg-neutral-800"
        >
          <IconX className="size-4" />
        </button>
      )}
    </motion.li>
  )
}
