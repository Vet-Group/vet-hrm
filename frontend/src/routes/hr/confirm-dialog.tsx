import type { ReactNode } from 'react'
import { Button, Dialog, DialogBody, DialogContent, DialogFooter, type UiError } from '@vet/ui'
import { ErrorNotice } from './error-notice'

/** A question before a step that cannot be taken back; the button names the step. A failure stays in this window. */
export function ConfirmDialog({
  open,
  title,
  confirmLabel,
  busy,
  disabled,
  error,
  onConfirm,
  onClose,
  children,
}: {
  open: boolean
  title: string
  /** null: there is nothing to confirm, so no button. */
  confirmLabel: string | null
  busy: boolean
  /** The question is not answered yet. */
  disabled?: boolean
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
          {confirmLabel === null ? null : (
            <Button variant="primary" size="touch" disabled={busy || disabled} onClick={onConfirm}>
              {busy ? 'Đang ghi…' : confirmLabel}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
