import React, {
    createContext,
    useCallback,
    useContext,
    useEffect,
    useMemo,
    useRef,
    useState,
} from 'react';

import { Button } from './Button';
import { Modal } from './Modal';

export interface ConfirmOptions {
    title: string;
    message?: React.ReactNode;
    confirmLabel?: string;
    cancelLabel?: string;
    /** Dangerous actions (deletion, zeroing the warehouse) are coloured red. */
    danger?: boolean;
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

    const confirm = useCallback<ConfirmFn>((options) => {
        return new Promise<boolean>((resolve) => {
            setPending({ ...options, resolve });
        });
    }, []);

    const settle = useCallback((value: boolean) => {
        pendingRef.current?.resolve(value);
        setPending(null);
    }, []);

    const api = useMemo(() => confirm, [confirm]);

    return (
        <ConfirmContext.Provider value={api}>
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
            </Modal>
        </ConfirmContext.Provider>
    );
};

// ConfirmProvider and its hook deliberately share one file: splitting the
// provider from the hook means two files per primitive purely for fast
// refresh in development.
// eslint-disable-next-line react-refresh/only-export-components
export function useConfirm(): ConfirmFn {
    const ctx = useContext(ConfirmContext);
    if (!ctx) {
        throw new Error(
            'useConfirm викликано поза ConfirmProvider — оберніть застосунок у <ConfirmProvider>.',
        );
    }
    return ctx;
}
