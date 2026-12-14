import * as React from "react"

type Theme = "light" | "dark"
const KEY = "costgov-theme"

interface ThemeCtx {
  resolved: Theme
  setTheme: (t: Theme) => void
  toggle: () => void
}

const Ctx = React.createContext<ThemeCtx | null>(null)

function initialTheme(): Theme {
  const url = new URLSearchParams(window.location.search).get("theme")
  if (url === "light" || url === "dark") return url
  const saved = window.localStorage.getItem(KEY)
  if (saved === "light" || saved === "dark") return saved
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light"
}

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const [resolved, setResolved] = React.useState<Theme>(initialTheme)

  React.useEffect(() => {
    document.documentElement.classList.toggle("dark", resolved === "dark")
  }, [resolved])

  const value = React.useMemo<ThemeCtx>(
    () => ({
      resolved,
      setTheme: (t) => {
        window.localStorage.setItem(KEY, t)
        setResolved(t)
      },
      toggle: () => {
        const t = resolved === "dark" ? "light" : "dark"
        window.localStorage.setItem(KEY, t)
        setResolved(t)
      },
    }),
    [resolved],
  )
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

// eslint-disable-next-line react/only-export-components
export function useTheme(): ThemeCtx {
  const c = React.useContext(Ctx)
  if (!c) throw new Error("useTheme must be used inside <ThemeProvider>")
  return c
}
