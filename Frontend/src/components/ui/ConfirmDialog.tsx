import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';

import { Button } from './Button';
import { Modal } from './Modal';

export interface ConfirmOptions {
    title: string;
    message?: React.ReactNode;
    confirmLabel?: string;
    cancelLabel?: string;
    /** Небезпечні дії (видалення, обнулення складу) фарбуємо червоним. */
    danger?: boolean;
}

type ConfirmFn = (options: ConfirmOptions) => Promise<boolean>;

const ConfirmContext = createContext<ConfirmFn | null>(null);

interface PendingState extends ConfirmOptions {
    resolve: (value: boolean) => void;
}

/**
 * Заміна нативному confirm().
 *
 * Нативне вікно не можна ані оформити, ані перекласти, ані зробити доступним
 * з клавіатури, і воно блокує весь застосунок. Тут — звичайна проміс-обгортка:
 *
 *     const confirm = useConfirm();
 *     if (await confirm({ title: 'Видалити працівника?', danger: true })) { ... }
 */
export const ConfirmProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
    const [pending, setPending] = useState<PendingState | null>(null);
    // Тримаємо копію в ref, щоб `settle` не перестворювався на кожну зміну
    // стану. Запис — в ефекті: правити ref під час рендера не можна.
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
                // Закриття підкладкою або Escape означає «ні» — це безпечніша
                // відповідь за замовчуванням для незворотних дій.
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

// ConfirmProvider і його хук свідомо лежать в одному файлі: розділяти провайдер
// і хук — це два файли на кожен примітив заради лише fast refresh
// у режимі розробки.
// eslint-disable-next-line react-refresh/only-export-components
export function useConfirm(): ConfirmFn {
    const ctx = useContext(ConfirmContext);
    if (!ctx) {
        throw new Error('useConfirm викликано поза ConfirmProvider — оберніть застосунок у <ConfirmProvider>.');
    }
    return ctx;
}
