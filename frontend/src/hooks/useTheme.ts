import { useCallback, useState } from 'react'

export type Theme = 'light' | 'dark'
const KEY = 'codeforge-theme'

export function useTheme(): [Theme, () => void] {
  const [theme, setTheme] = useState<Theme>(() => (document.documentElement.classList.contains('dark') ? 'dark' : 'light'))
  const toggle = useCallback(() => {
    setTheme((current) => {
      const next = current === 'dark' ? 'light' : 'dark'
      document.documentElement.classList.toggle('dark', next === 'dark')
      try {
        localStorage.setItem(KEY, next)
      } catch {
        /* storage unavailable (private mode): theme still applies for this page */
      }
      return next
    })
  }, [])
  return [theme, toggle]
}
