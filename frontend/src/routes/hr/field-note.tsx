/** What is wrong with a field, on the full width under it: for a field in a narrow column, whose own line of error would
 *  break a sentence of the server into five. The field names it with `aria-describedby` and is `aria-invalid`. */
export function FieldNote({ id, focusable, children }: { id?: string; focusable?: boolean; children: string }) {
  return (
    <p id={id} role="alert" tabIndex={focusable ? -1 : undefined} className="m-0 text-[13px] text-danger-strong outline-none">
      {children}
    </p>
  )
}
