import { createContext, useContext } from 'react'
import type { AuthResponse, User } from '@/api/client'

export interface Auth {
  user: User
  setUser: (user: User) => void
  signOut: () => Promise<void>
}

export const AuthContext = createContext<Auth | null>(null)

/** The signed-in user. Only for screens behind sign-in. */
export function useAuth(): Auth {
  const auth = useContext(AuthContext)
  if (!auth) throw new Error('useAuth needs a signed-in user')
  return auth
}

export interface AuthPageProps {
  onSignedIn: (auth: AuthResponse) => void
}
