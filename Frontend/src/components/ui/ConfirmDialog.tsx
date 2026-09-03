import React, {
    createContext,
    use,
    useCallback,
    useEffect,
    useMemo,
    useRef,
    useState,
} from 'react';

import { Button } from './Button';
import { Input } from './Input';
import { Modal } from './Modal';

export interface ConfirmOptions {
    title: string;
    message?: React.ReactNode;
    confirmLabel?: string;
    cancelLabel?: string;
    /** Dangerous actions (deletion, zeroing the warehouse) are coloured red. */
    danger?: boolean;
    /**
     * A word the person must retype before the confirming button will work —
     * the surname being erased, the name of the reason being dropped.
     *
     * For the deletes that no screen can undo. Confirming is otherwise the
     * same gesture as the one that opened the dialog, made by the same finger
     * a moment later, so the dialog asks for the one thing a reflex cannot
     * supply: the name of what is about to go, read off the sentence above it.
     *
     * Reserve it for the irreversible. Asking on an action that can simply be
     * repeated teaches people to type past the box without reading.
     */
    requireText?: string;
}

type ConfirmFn = (options: ConfirmOptions) => Promise<boolean>;

const ConfirmContext = createContext<ConfirmFn | null>(null);

interface PendingState extends ConfirmOptions {
    resolve: (value: boolean) => void;
}

/**
 * A replacement for the native confirm().
 *
 * The native dialog cannot be styled, translated or made keyboard accessible,
 * and it blocks the whole application. This is a plain promise wrapper:
 *
 *     const confirm = useConfirm();
 *     if (await confirm({ title: 'Видалити працівника?', danger: true })) { ... }
 */
export const ConfirmProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
    const [pending, setPending] = useState<PendingState | null>(null);
    // A copy is kept in a ref so `settle` is not recreated on every state
    // change. The write happens in an effect: a ref must not be mutated during render.
    const pendingRef = useRef<PendingState | null>(null);
    useEffect(() => {
        pendingRef.current = pending;
    }, [pending]);

    /** What has been typed into the `requireText` box of the open dialog. */
    const [typed, setTyped] = useState('');

    const confirm = useCallback<ConfirmFn>((options) => {
        return new Promise<boolean>((resolve) => {
            // Cleared on open, not on close: the same dialog asked for twice
            // in a row would otherwise reopen already satisfied by the answer
            // to the previous question.
            setTyped('');
            setPending({ ...options, resolve });
        });
    }, []);

    const settle = useCallback((value: boolean) => {
        pendingRef.current?.resolve(value);
        setPending(null);
    }, []);

    // Case and surrounding spaces are ignored. The box is there to prove the
    // person read which name they are erasing; «пішов» proves that exactly as
    // well as «Пішов», and refusing it would only make the gate feel broken.
    const required = pending?.requireText?.trim() ?? '';
    const answered = !required || typed.trim().toLocaleLowerCase() === required.toLocaleLowerCase();

    const api = useMemo(() => confirm, [confirm]);

    return (
        <ConfirmContext value={api}>
            {children}

            <Modal
                isOpen={pending !== null}
                // Dismissing via the backdrop or Escape means "no" -- the safer default
                // answer for irreversible actions.
                onClose={() => settle(false)}
                title={pending?.title}
                size="sm"
                footer={
                    <>
                        <Button variant="secondary" onClick={() => settle(false)}>
                            {pending?.cancelLabel ?? 'Скасувати'}
                        </Button>
                        <Button
                            variant={pending?.danger ? 'danger' : 'primary'}
                            disabled={!answered}
                            onClick={() => settle(true)}
                        >
                            {pending?.confirmLabel ?? 'Підтвердити'}
                        </Button>
                    </>
                }
            >
                {pending?.message ? (
                    <p className="text-sm leading-relaxed text-ink-muted">{pending.message}</p>
                ) : null}

                {required && (
                    <div className="mt-4">
                        <Input
                            inputSize="sm"
                            autoComplete="off"
                            label={`Щоб підтвердити, введіть «${required}»`}
                            placeholder={required}
                            value={typed}
                            onChange={(e) => setTyped(e.target.value)}
                        />
                    </div>
                )}
            </Modal>
        </ConfirmContext>
    );
};

// ConfirmProvider and its hook deliberately share one file: splitting the
// provider from the hook means two files per primitive purely for fast
// refresh in development.
// eslint-disable-next-line react-refresh/only-export-components
export function useConfirm(): ConfirmFn {
    const ctx = use(ConfirmContext);
    if (!ctx) {
        throw new Error(
            'useConfirm викликано поза ConfirmProvider — оберніть застосунок у <ConfirmProvider>.',
        );
    }
    return ctx;
}
