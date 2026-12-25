import { MotionConfig } from 'motion/react'
import { useCallback, useEffect, useState } from 'react'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router'
import {
  ApiError,
  errorMessage,
  refreshSession,
  request,
  setAccessToken,
  setSignedOutHandler,
  type AuthResponse,
  type User,
} from '@/api/client'
import { Button } from '@/components/ui/button'
import { AuthContext } from '@/features/auth/auth'
import { LoginPage, SignupPage } from '@/features/auth/AuthPages'
import { AppShell } from '@/features/workspace/AppShell'

function App() {
  // undefined: not known yet; null: signed out
  const [user, setUser] = useState<User | null | undefined>(undefined)
  const [error, setError] = useState('')

  const restore = useCallback(async () => {
    try {
      setUser((await refreshSession()).user)
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setUser(null)
      else setError(errorMessage(e))
    }
  }, [])

  useEffect(() => {
    setSignedOutHandler(() => {
      setAccessToken(null)
      setUser(null)
    })
    // The user is only set after the request, not during this effect.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void restore()
  }, [restore])

  async function signOut() {
    await request('/auth/logout', { method: 'POST' })
    setAccessToken(null)
    setUser(null)
  }

  const onSignedIn = (auth: AuthResponse) => setUser(auth.user)

  return (
    <MotionConfig reducedMotion="user">
      <BrowserRouter>
        {user === undefined ? (
          error && (
            <div className="flex min-h-svh flex-col items-center justify-center gap-4 px-5 text-center">
              <p role="alert">{error}</p>
              <Button
                onClick={() => {
                  setError('')
                  void restore()
                }}
              >
                Try again
              </Button>
            </div>
          )
        ) : user === null ? (
          <Routes>
            <Route path="/login" element={<LoginPage onSignedIn={onSignedIn} />} />
            <Route path="/signup" element={<SignupPage onSignedIn={onSignedIn} />} />
            <Route path="*" element={<Navigate to="/login" replace />} />
          </Routes>
        ) : (
          <AuthContext value={{ user, setUser, signOut }}>
            <AppShell key={user.id} />
          </AuthContext>
        )}
      </BrowserRouter>
    </MotionConfig>
  )
}

export default App
