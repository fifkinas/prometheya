import { Button, Modal } from '@/components/ui';

import { EXCEPTION_BADGE, type RightsException } from './rightsExceptions';

export interface PostChangeRightsDialogProps {
    fullName: string;
    fromLabel: string;
    toLabel: string;
    /** Your own dossier — the sessions sentence says so. */
    isSelf: boolean;
    /**
     * The exceptions «Застосувати права посади» would remove. `null` when this
     * viewer cannot read them (the rights payload is behind `assign_roles`):
     * both answers are offered then, without a list.
     */
    exceptions: RightsException[] | null;
    onApply: () => void;
    onKeep: () => void;
    onCancel: () => void;
}

/**
 * «Змінити посаду?» — the question a post change asks before it is sent.
 *
 * «К-N6», the owner's question 11 of 11.09.2026, answered (a). Since D1 a
 * post change applied the new post's base and wiped the person's personal
 * exceptions after one `confirm()` that said they would vanish without saying
 * which. Now the body names every one of them, and the answer is a choice:
 *
 * - «Застосувати права посади» — the default, and first: the D1 behaviour.
 * - «Залишити персональні винятки» — the new base with the same exceptions on
 *   top. Not offered when there are none to keep: the two answers would then
 *   be one act under two names.
 * - «Скасувати» — nothing is sent; so are Escape and the backdrop.
 *
 * No red anywhere: either answer can be undone from «Права», one checkbox or
 * one «Повернути права посади» away.
 */
export default function PostChangeRightsDialog({
    fullName,
    fromLabel,
    toLabel,
    isSelf,
    exceptions,
    onApply,
    onKeep,
    onCancel,
}: PostChangeRightsDialogProps) {
    const canKeep = exceptions === null || exceptions.length > 0;

    return (
        <Modal
            isOpen
            onClose={onCancel}
            title="Змінити посаду?"
            size="sm"
            footer={
                // A column rather than the footer's row: three labels this long
                // wrap into an order nobody chose, and the default must read
                // first.
                <div className="flex w-full flex-col gap-2">
                    <Button variant="primary" onClick={onApply}>
                        Застосувати права посади
                    </Button>
                    {canKeep && (
                        <Button variant="secondary" onClick={onKeep}>
                            Залишити персональні винятки
                        </Button>
                    )}
                    <Button variant="ghost" onClick={onCancel}>
                        Скасувати
                    </Button>
                </div>
            }
        >
            <p className="text-sm leading-relaxed text-ink-muted">
                {`${fullName}: ${fromLabel} → ${toLabel}. `}
                {isSelf
                    ? 'Це ваш власний профіль — ваша сесія завершиться, увійти доведеться заново.'
                    : 'Активні сесії людини буде завершено — увійти доведеться заново.'}
            </p>

            {exceptions && exceptions.length > 0 && (
                <div className="mt-4">
                    <p className="text-sm font-semibold text-ink">
                        Персональні винятки, які зникнуть ({exceptions.length}):
                    </p>
                    <ul
                        aria-label="Персональні винятки"
                        className="mt-2 flex flex-col divide-y divide-line rounded-md border border-line"
                    >
                        {exceptions.map((e) => (
                            <li
                                key={`${e.kind}:${e.code}`}
                                className="flex items-baseline justify-between gap-3 px-3 py-2 text-sm"
                            >
                                <span className="min-w-0 text-ink">{e.label}</span>
                                <span className="shrink-0 text-xs text-ink-muted">
                                    {EXCEPTION_BADGE[e.kind]}
                                </span>
                            </li>
                        ))}
                    </ul>
                </div>
            )}
        </Modal>
    );
}
