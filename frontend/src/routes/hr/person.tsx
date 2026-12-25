import { cn, initials, personColours } from '@vet/ui'

/**
 * The disc with a person's initials that stands before their name. It says nothing the name does not, so it is hidden from
 * a screen reader. The colour follows the name: these lists carry no account.
 */
export const PersonAvatar = ({ name, className }: { name: string; className?: string }) => {
  const { color, background } = personColours(name)
  return (
    <span aria-hidden style={{ color, background }} className={cn('grid size-7 shrink-0 place-items-center rounded-full text-[12px] font-medium leading-none', className)}>
      {initials(name)}
    </span>
  )
}
