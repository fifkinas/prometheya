import { useState } from 'react';

import { Button, Modal } from '@/components/ui';
import type { ArchiveChoice } from '@/lib/workerStatus';

const CHOICES: { value: ArchiveChoice; label: string; hint: string }[] = [
    {
        value: 'dismissed',
        label: 'Звільнений',
        hint: 'Людина пішла із заводу.',
    },
    {
        value: 'duplicate',
        label: 'Дубль реєстрації',
        hint: 'Ту саму людину зареєстрували двічі - ця картка зайва.',
    },
];

export interface ArchiveWorkerDialogProps {
    fullName: string;
    /** What leaving the roster means on this screen, said by the screen. */
    message: string;
    isPending?: boolean;
    onConfirm: (reason: ArchiveChoice) => void;
    onCancel: () => void;
}

/**
 * «Архівувати …?» — the one way a person leaves the roster («Ш-3»).
 *
 * The owner, 16.10.2026: «ничего не удаляется». The hard delete is gone from
 * every screen, and the card typed twice — the case it used to answer — is
 * archived like a leaver, under its own reason. The reason is a choice made
 * here rather than a second button on the card, because the two outcomes are
 * the same act on the same row and differ only in what the journal says.
 *
 * Not red: the archive is reversible from «Штат» → «Архів».
 */
export default function ArchiveWorkerDialog({
    fullName,
    message,
    isPending = false,
    onConfirm,
    onCancel,
}: ArchiveWorkerDialogProps) {
    const [reason, setReason] = useState<ArchiveChoice>('dismissed');

    return (
        <Modal
            isOpen
            onClose={onCancel}
            title={`Архівувати ${fullName}?`}
            size="sm"
            footer={
                <>
                    <Button variant="secondary" onClick={onCancel}>
                        Скасувати
                    </Button>
                    <Button
                        variant="primary"
                        isLoading={isPending}
                        onClick={() => onConfirm(reason)}
                    >
                        Архівувати
                    </Button>
                </>
            }
        >
            <p className="text-sm leading-relaxed text-ink-muted">{message}</p>
            <p id="archive-reason-label" className="mt-4 text-sm font-semibold text-ink">
                Причина
            </p>
            <div
                role="radiogroup"
                aria-labelledby="archive-reason-label"
                className="mt-2 flex flex-col gap-2"
            >
                {CHOICES.map((choice) => {
                    const selected = reason === choice.value;
                    return (
                        <button
                            key={choice.value}
                            type="button"
                            role="radio"
                            aria-checked={selected}
                            onClick={() => setReason(choice.value)}
                            className={[
                                'rounded-md border px-3 py-2 text-left transition-colors',
                                selected
                                    ? 'border-accent bg-surface-hover'
                                    : 'border-line hover:bg-surface-hover',
                            ].join(' ')}
                        >
                            <span className="block text-sm font-semibold text-ink">
                                {choice.label}
                            </span>
                            <span className="block text-xs text-ink-muted">{choice.hint}</span>
                        </button>
                    );
                })}
            </div>
        </Modal>
    );
}
