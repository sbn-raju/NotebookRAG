import { useState, type FormEvent, type ReactNode } from 'react'
import { Link } from 'react-router'
import { authenticate, errorMessage } from '@/api/client'
import { Field } from '@/components/Field'
import { FormMessage } from '@/components/FormMessage'
import { Button } from '@/components/ui/button'
import { Spotlight } from '@/components/ui/spotlight'
import type { AuthPageProps } from './auth'

interface AuthFormProps extends AuthPageProps {
  title: string
  action: string
  path: string
  footer: ReactNode
  children: ReactNode
}

function AuthForm({ title, action, path, footer, children, onSignedIn }: AuthFormProps) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      onSignedIn(await authenticate(path, Object.fromEntries(new FormData(e.currentTarget))))
    } catch (e) {
      setError(errorMessage(e))
      setBusy(false)
    }
  }

  return (
    <div className="relative flex min-h-svh items-center justify-center overflow-hidden px-5 py-12">
      {/* Light beams only read on a dark background. */}
      <div aria-hidden className="hidden dark:block">
        <Spotlight />
      </div>
      <main className="relative w-full max-w-sm">
        <p className="font-semibold tracking-tight text-neutral-900 dark:text-neutral-100">NotebookRAG</p>
        <h1 className="mt-8 text-3xl font-semibold tracking-tight text-neutral-900 dark:text-neutral-50">
          {title}
        </h1>
        <form onSubmit={submit} className="mt-8 space-y-5">
          {children}
          <FormMessage error={error} />
          <Button type="submit" disabled={busy} className="w-full">
            {action}
          </Button>
        </form>
        <p className="mt-6 text-sm">{footer}</p>
      </main>
    </div>
  )
}

const link =
  'font-medium text-neutral-900 underline underline-offset-4 outline-sky-500 focus-visible:outline-2 dark:text-neutral-100'

export function LoginPage(props: AuthPageProps) {
  return (
    <AuthForm
      {...props}
      title="Log in"
      action="Log in"
      path="/auth/login"
      footer={
        <>
          New here?{' '}
          <Link to="/signup" className={link}>
            Create an account
          </Link>
        </>
      }
    >
      <Field label="Email" name="email" type="email" autoComplete="email" required />
      <Field
        label="Password"
        name="password"
        type="password"
        autoComplete="current-password"
        maxLength={128}
        required
      />
    </AuthForm>
  )
}

export function SignupPage(props: AuthPageProps) {
  return (
    <AuthForm
      {...props}
      title="Create an account"
      action="Create account"
      path="/auth/signup"
      footer={
        <>
          Already have an account?{' '}
          <Link to="/login" className={link}>
            Log in
          </Link>
        </>
      }
    >
      <Field label="Name" name="name" autoComplete="name" maxLength={100} required />
      <Field label="Email" name="email" type="email" autoComplete="email" required />
      <Field
        label="Password"
        name="password"
        type="password"
        autoComplete="new-password"
        hint="At least 8 characters"
        minLength={8}
        maxLength={128}
        required
      />
    </AuthForm>
  )
}
