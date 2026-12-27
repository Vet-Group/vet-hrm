import { ErrorNotice as ServerErrorNotice, Notice, type UiError } from '@vet/ui'

/** No answer came back (the connection dropped, a gateway gave up): the server may have done the work all the same. */
const isUnsure = (error: UiError) => error.kind === 'offline' || [502, 503, 504].includes(error.status)

/**
 * A failed action. Without an answer it does not claim that nothing was written, as the shared notice does: a request
 * sent from a phone that lost its connection would be filed twice.
 */
export function ErrorNotice({ error }: { error: UiError }) {
  if (!isUnsure(error)) return <ServerErrorNotice error={error} />
  return (
    <Notice tone="danger" title={error.title}>
      Chưa nhận được trả lời của máy chủ.
      <span className="mt-1 block">Chưa rõ thao tác đã được ghi hay chưa. Tải lại trang và kiểm tra trước khi bấm lại.</span>
    </Notice>
  )
}
