// Aceternity UI: https://ui.aceternity.com/components/file-upload
// Changed: accepts several files, works from the keyboard, and leaves showing
// the chosen files to the parent.
import { IconUpload } from '@tabler/icons-react'
import { motion } from 'motion/react'
import { useDropzone } from 'react-dropzone'
import { cn } from '@/lib/utils'

const cardVariant = {
  initial: { x: 0, y: 0 },
  animate: { x: 8, y: -8, opacity: 0.9 },
}

const outlineVariant = {
  initial: { opacity: 0 },
  animate: { opacity: 1 },
}

interface FileUploadProps {
  title: string
  hint: string
  accept: string // extensions for the file picker; dropped files are not filtered
  onFiles: (files: File[]) => void
}

export function FileUpload({ title, hint, accept, onFiles }: FileUploadProps) {
  const { getRootProps, getInputProps, isDragActive } = useDropzone({ onDrop: onFiles })

  return (
    <div
      {...getRootProps({ role: 'button', 'aria-label': `${title}. ${hint}` })}
      className="rounded-2xl outline-offset-4 outline-sky-500 focus-visible:outline-2"
    >
      <input {...getInputProps({ accept })} />
      <motion.div
        initial="initial"
        animate={isDragActive ? 'animate' : 'initial'}
        whileHover="animate"
        className={cn(
          'group/file relative cursor-pointer overflow-hidden rounded-2xl border border-neutral-200 px-4 py-6 transition-colors dark:border-neutral-800',
          isDragActive && 'border-sky-500 dark:border-sky-500',
        )}
      >
        <div
          aria-hidden
          className="absolute inset-0 [mask-image:radial-gradient(ellipse_at_center,white,transparent)]"
        >
          <GridPattern />
        </div>
        <div className="relative flex flex-col items-center text-center">
          <div className="relative mb-5 size-14">
            <motion.div
              variants={outlineVariant}
              className="absolute inset-0 rounded-lg border border-dashed border-sky-500"
            />
            <motion.div
              variants={cardVariant}
              transition={{ type: 'spring', stiffness: 300, damping: 20 }}
              className="relative flex size-14 items-center justify-center rounded-lg bg-white shadow-[0_10px_50px_rgba(0,0,0,0.1)] dark:bg-neutral-900"
            >
              <IconUpload className="size-5 text-neutral-700 dark:text-neutral-300" />
            </motion.div>
          </div>
          <p className="text-sm font-medium text-neutral-900 dark:text-neutral-100">
            {isDragActive ? 'Drop to upload' : title}
          </p>
          <p className="mt-1 text-sm">{hint}</p>
        </div>
      </motion.div>
    </div>
  )
}

function GridPattern() {
  const columns = 41
  const rows = 11
  return (
    <div className="flex shrink-0 scale-105 flex-wrap items-center justify-center gap-px bg-neutral-100 dark:bg-neutral-900">
      {Array.from({ length: rows * columns }, (_, i) => (
        <div
          key={i}
          className={cn(
            'size-10 shrink-0 rounded-[2px] bg-neutral-50 dark:bg-neutral-950',
            i % 2 === 1 &&
              'shadow-[0_0_1px_3px_rgba(255,255,255,1)_inset] dark:shadow-[0_0_1px_3px_rgba(0,0,0,1)_inset]',
          )}
        />
      ))}
    </div>
  )
}
