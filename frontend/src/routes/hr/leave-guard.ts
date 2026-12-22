import { useEffect } from 'react'

export const LEAVE_QUESTION = 'Nội dung đang nhập chưa được gửi. Bỏ và rời đi?'

/**
 * Asks before input is lost: on reload, on closing the tab and on a click on a link.
 * shortcut: the shell's BrowserRouter has no blocker, so the browser's Back button is not caught; use `useBlocker`
 * once the shell moves to a data router.
 */
export function useLeaveGuard(dirty: boolean) {
  useEffect(() => {
    if (!dirty) return
    const unload = (event: BeforeUnloadEvent) => event.preventDefault()
    const click = (event: MouseEvent) => {
      if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
      const link = (event.target as Element).closest?.('a[href]')
      if (!link || link.getAttribute('target') === '_blank' || window.confirm(LEAVE_QUESTION)) return
      event.preventDefault()
      event.stopPropagation()
    }
    window.addEventListener('beforeunload', unload)
    document.addEventListener('click', click, true)
    return () => {
      window.removeEventListener('beforeunload', unload)
      document.removeEventListener('click', click, true)
    }
  }, [dirty])
}
