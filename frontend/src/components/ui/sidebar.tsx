// Aceternity UI: https://ui.aceternity.com/components/sidebar
// Changed: always open on desktop. On phones it is a native dialog, which
// traps focus and closes with Escape.
import { IconMenu2, IconX } from '@tabler/icons-react'
import { motion } from 'motion/react'
import { useEffect, useRef, type ReactNode } from 'react'

interface SidebarProps {
  title: string // shown in the phone's top bar
  open: boolean // phones only
  setOpen: (open: boolean) => void
  children: ReactNode
}

const iconButton =
  '-m-2 cursor-pointer rounded-md p-2 text-neutral-800 outline-sky-500 focus-visible:outline-2 dark:text-neutral-200'

export function Sidebar({ title, open, setOpen, children }: SidebarProps) {
  const dialog = useRef<HTMLDialogElement>(null)

  useEffect(() => {
    if (open) dialog.current?.showModal()
    else dialog.current?.close()
  }, [open])

  return (
    <>
      <aside className="hidden w-64 shrink-0 flex-col border-r border-neutral-200 bg-neutral-50 p-3 md:flex dark:border-neutral-800 dark:bg-neutral-900">
        {children}
      </aside>
      <header className="flex h-12 shrink-0 items-center gap-4 border-b border-neutral-200 px-4 md:hidden dark:border-neutral-800">
        <button type="button" aria-label="Open menu" onClick={() => setOpen(true)} className={iconButton}>
          <IconMenu2 className="size-5" />
        </button>
        <span className="truncate text-sm font-medium text-neutral-900 dark:text-neutral-100">{title}</span>
      </header>
      <dialog
        ref={dialog}
        aria-label="Menu"
        onClose={() => setOpen(false)}
        onClick={(e) => e.target === e.currentTarget && setOpen(false)}
        className="m-0 h-dvh max-h-none w-full max-w-none bg-transparent backdrop:bg-black/50 md:hidden"
      >
        {open && (
          <motion.div
            initial={{ x: '-100%' }}
            animate={{ x: 0 }}
            transition={{ duration: 0.2, ease: 'easeOut' }}
            className="flex h-full w-72 max-w-[85vw] flex-col bg-white p-3 text-neutral-600 dark:bg-neutral-900 dark:text-neutral-400"
          >
            <div className="flex justify-end p-2">
              <button type="button" aria-label="Close menu" onClick={() => setOpen(false)} className={iconButton}>
                <IconX className="size-5" />
              </button>
            </div>
            {children}
          </motion.div>
        )}
      </dialog>
    </>
  )
}
