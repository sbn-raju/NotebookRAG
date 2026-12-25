export function FormMessage({ error, success }: { error?: string; success?: string }) {
  if (error)
    return (
      <p role="alert" className="text-sm text-red-700 dark:text-red-400">
        {error}
      </p>
    )
  if (success)
    return (
      <p role="status" className="text-sm text-emerald-700 dark:text-emerald-400">
        {success}
      </p>
    )
  return null
}
