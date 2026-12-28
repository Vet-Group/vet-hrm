import { ErrorNotice as ServerErrorNotice, Notice, type UiError } from '@vet/ui'

/** Whether a failure leaves open what the server did: no answer came, or the proxy gave up on it. */
export const isUnknown = ({ kind, status }: UiError): boolean => kind === 'offline' || [502, 503, 504].includes(status ?? 0)

/**
 * A failed action. Without an answer it does not claim that nothing was written, as the shared notice does: a request
 * sent from a phone that lost its connection would be filed twice.
 */
export function ErrorNotice({ error }: { error: UiError }) {
  if (!isUnknown(error)) return <ServerErrorNotice error={error} />
  return (
    <Notice tone="danger" title={error.title}>
      Chưa nhận được trả lời của máy chủ.
      <span className="mt-1 block">Chưa rõ thao tác đã được ghi hay chưa. Khi có mạng, xem lại danh sách trước khi bấm lại.</span>
    </Notice>
  )
}
