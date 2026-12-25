import { IconLogout, IconPlus, IconUser } from '@tabler/icons-react'
import { useCallback, useEffect, useState } from 'react'
import { Navigate, NavLink, Route, Routes, useNavigate, useParams } from 'react-router'
import { errorMessage } from '@/api/client'
import { createSession, loadSessions, type Session } from '@/api/sessions'
import { FormMessage } from '@/components/FormMessage'
import { Button } from '@/components/ui/button'
import { Sidebar } from '@/components/ui/sidebar'
import { AccountPage } from '@/features/account/AccountPage'
import { useAuth } from '@/features/auth/auth'
import { cn } from '@/lib/utils'
import { Workspace } from './Workspace'

const row =
  'flex h-9 w-full shrink-0 cursor-pointer items-center gap-2 rounded-md px-2.5 text-sm outline-sky-500 hover:bg-neutral-200/60 focus-visible:outline-2 dark:hover:bg-neutral-800'

const navRow = ({ isActive }: { isActive: boolean }) =>
  cn(row, isActive && 'bg-neutral-200/80 font-medium text-neutral-900 dark:bg-neutral-800 dark:text-neutral-100')

/** Everything behind sign-in: the menu and the current screen. */
export function AppShell() {
  const { user, signOut } = useAuth()
  const navigate = useNavigate()
  const [sessions, setSessions] = useState<Session[] | null>(null)
  const [menuOpen, setMenuOpen] = useState(false)
  const [error, setError] = useState('')
  const closeMenu = () => setMenuOpen(false)

  const reload = useCallback(async () => {
    try {
      setSessions(await loadSessions())
      setError('')
    } catch (e) {
      setError(errorMessage(e))
    }
  }, [])

  useEffect(() => {
    // The list only changes after the request, not during this effect.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void reload()
  }, [reload])

  async function run(action: () => Promise<void>) {
    try {
      setError('')
      await action()
    } catch (e) {
      setError(errorMessage(e))
    }
  }

  const newSession = () =>
    run(async () => {
      closeMenu()
      // Reuse a session that has nothing in it yet.
      let session = sessions?.find((s) => s.title === null)
      if (!session) {
        session = await createSession()
        const created = session
        setSessions((all) => [created, ...(all ?? [])])
      }
      await navigate(`/sessions/${session.id}`)
    })

  return (
    <div className="flex h-dvh flex-col md:flex-row">
      <Sidebar title="NotebookRAG" open={menuOpen} setOpen={setMenuOpen}>
        <p className="hidden px-2.5 py-2 font-semibold tracking-tight text-neutral-900 md:block dark:text-neutral-100">
          NotebookRAG
        </p>
        <Button variant="secondary" className="mt-2 shrink-0" onClick={() => void newSession()}>
          <IconPlus aria-hidden className="size-4" />
          New session
        </Button>
        <nav aria-label="Sessions" className="mt-4 flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto">
          {sessions?.map((s) => (
            <NavLink key={s.id} to={`/sessions/${s.id}`} onClick={closeMenu} className={navRow}>
              <span className="truncate">{s.title ?? 'New session'}</span>
            </NavLink>
          ))}
        </nav>
        <div className="mt-3 flex flex-col gap-0.5 border-t border-neutral-200 pt-3 dark:border-neutral-800">
          <NavLink to="/account" onClick={closeMenu} className={navRow}>
            <IconUser aria-hidden className="size-4 shrink-0" />
            <span className="truncate">{user.name}</span>
          </NavLink>
          <button type="button" className={row} onClick={() => void run(signOut)}>
            <IconLogout aria-hidden className="size-4 shrink-0" />
            Log out
          </button>
        </div>
      </Sidebar>

      <main className="flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto">
        {error && (
          <div className="flex items-center justify-between gap-4 border-b border-neutral-200 px-5 py-2 dark:border-neutral-800">
            <FormMessage error={error} />
            <Button variant="secondary" className="h-8" onClick={() => void reload()}>
              Try again
            </Button>
          </div>
        )}
        <Routes>
          <Route path="/sessions/:id" element={<SessionScreen sessions={sessions} onChanged={reload} />} />
          <Route path="/account" element={<AccountPage />} />
          <Route path="*" element={sessions && <Navigate to={`/sessions/${sessions[0].id}`} replace />} />
        </Routes>
      </main>
    </div>
  )
}

function SessionScreen({ sessions, onChanged }: { sessions: Session[] | null; onChanged: () => void }) {
  const { id } = useParams()
  if (!sessions || !id) return null
  // An old link, or one from another account.
  if (!sessions.some((s) => s.id === id)) return <Navigate to="/" replace />
  // The key gives every session its own state.
  return <Workspace key={id} sessionId={id} onChanged={onChanged} />
}
