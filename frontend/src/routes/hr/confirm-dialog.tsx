import type { ReactNode } from 'react'
import { Button, Dialog, DialogBody, DialogContent, DialogFooter, ErrorNotice, type UiError } from '@vet/ui'

/** A question before a step that cannot be taken back; the button names the step. A failure stays in this window. */
export function ConfirmDialog({
  open,
  title,
  confirmLabel,
  busy,
  error,
  onConfirm,
  onClose,
  children,
}: {
  open: boolean
  title: string
  confirmLabel: string
  busy: boolean
  error?: UiError | null
  onConfirm: () => void
  onClose: () => void
  children: ReactNode
}) {
  return (
    <Dialog open={open} onOpenChange={(next) => (!next && !busy ? onClose() : undefined)}>
      <DialogContent title={title}>
        <DialogBody>
          {children}
          {error ? <ErrorNotice error={error} /> : null}
        </DialogBody>
        <DialogFooter>
          <Button size="touch" disabled={busy} onClick={onClose}>
            Đóng
          </Button>
          <Button variant="primary" size="touch" disabled={busy} onClick={onConfirm}>
            {busy ? 'Đang ghi…' : confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
