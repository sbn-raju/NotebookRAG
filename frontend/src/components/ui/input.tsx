// Aceternity UI: https://ui.aceternity.com/components/signup-form
// Changed: typed, without forwardRef, and the glow uses this app's accent colour.
import { motion, useMotionTemplate, useMotionValue } from 'motion/react'
import { useState, type ComponentProps, type MouseEvent } from 'react'
import { cn } from '@/lib/utils'

export function Input({ className, ...props }: ComponentProps<'input'>) {
  const [hovered, setHovered] = useState(false)
  const x = useMotionValue(0)
  const y = useMotionValue(0)
  const background = useMotionTemplate`radial-gradient(${hovered ? 100 : 0}px circle at ${x}px ${y}px, var(--color-sky-500), transparent 80%)`

  function follow({ currentTarget, clientX, clientY }: MouseEvent<HTMLDivElement>) {
    const { left, top } = currentTarget.getBoundingClientRect()
    x.set(clientX - left)
    y.set(clientY - top)
  }

  return (
    <motion.div
      style={{ background }}
      onMouseMove={follow}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      className="rounded-lg p-px"
    >
      <input
        className={cn(
          'h-10 w-full rounded-[7px] bg-white px-3 text-base text-neutral-900 ring-1 ring-neutral-300 outline-none placeholder:text-neutral-500 focus-visible:ring-2 focus-visible:ring-sky-500 disabled:opacity-60 sm:text-sm dark:bg-neutral-900 dark:text-neutral-100 dark:ring-neutral-700',
          className,
        )}
        {...props}
      />
    </motion.div>
  )
}
