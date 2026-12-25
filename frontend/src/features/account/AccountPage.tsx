import { useState, type FormEvent } from 'react'
import { authenticate, errorMessage, refreshSession, requestJson, type User } from '@/api/client'
import { Field } from '@/components/Field'
import { FormMessage } from '@/components/FormMessage'
import { Button } from '@/components/ui/button'
import { useAuth } from '@/features/auth/auth'

const heading = 'text-lg font-medium text-neutral-900 dark:text-neutral-100'

export function AccountPage() {
  return (
    <div className="mx-auto w-full max-w-md px-5 py-10">
      <h1 className="text-2xl font-semibold tracking-tight text-neutral-900 dark:text-neutral-50">
        Your account
      </h1>
      <ProfileForm />
      <PasswordForm />
    </div>
  )
}

function ProfileForm() {
  const { user, setUser } = useAuth()
  const [message, setMessage] = useState<{ error?: string; success?: string }>({})
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const name = new FormData(e.currentTarget).get('name')
    setBusy(true)
    setMessage({})
    try {
      setUser(await requestJson<User>('/auth/me', { method: 'PATCH', body: { name } }))
      setMessage({ success: 'Name saved' })
    } catch (e) {
      setMessage({ error: errorMessage(e) })
    }
    setBusy(false)
  }

  return (
    <form onSubmit={submit} className="mt-8 space-y-5">
      <h2 className={heading}>Profile</h2>
      <Field label="Name" name="name" defaultValue={user.name} autoComplete="name" maxLength={100} required />
      <Field label="Email" value={user.email} disabled />
      <FormMessage {...message} />
      <Button type="submit" disabled={busy}>
        Save name
      </Button>
    </form>
  )
}

function PasswordForm() {
  const { user } = useAuth()
  const [message, setMessage] = useState<{ error?: string; success?: string }>({})
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const form = e.currentTarget
    setBusy(true)
    setMessage({})
    try {
      await refreshSession() // the access token may have expired while this form was open
      await authenticate('/auth/password', Object.fromEntries(new FormData(form)))
      form.reset()
      setMessage({ success: 'Password changed. Your other devices are signed out.' })
    } catch (e) {
      setMessage({ error: errorMessage(e) })
    }
    setBusy(false)
  }

  return (
    <form
      onSubmit={submit}
      className="mt-10 space-y-5 border-t border-neutral-200 pt-10 dark:border-neutral-800"
    >
      <h2 className={heading}>Password</h2>
      {/* Tells password managers which account this is. */}
      <input type="text" autoComplete="username" value={user.email} readOnly hidden />
      <Field
        label="Current password"
        name="current_password"
        type="password"
        autoComplete="current-password"
        maxLength={128}
        required
      />
      <Field
        label="New password"
        name="new_password"
        type="password"
        autoComplete="new-password"
        hint="At least 8 characters"
        minLength={8}
        maxLength={128}
        required
      />
      <FormMessage {...message} />
      <Button type="submit" disabled={busy}>
        Change password
      </Button>
    </form>
  )
}
