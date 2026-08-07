import React, { useCallback, useEffect, useId, useRef } from 'react';
import { createPortal } from 'react-dom';

export interface ModalProps {
    isOpen: boolean;
    onClose: () => void;
    title?: React.ReactNode;
    description?: React.ReactNode;
    children: React.ReactNode;
    footer?: React.ReactNode;
    size?: 'sm' | 'md' | 'lg' | 'xl';
    /** Заборонити закриття кліком по підкладці й клавішею Escape. */
    dismissible?: boolean;
    /**
     * bottom — «шторка» знизу екрана. Не косметика: на планшеті в цеху
     * верх екрана пальцем не дістати, тому вибір причини відсутності
     * і скарга по зміні відкриваються саме там.
     */
    placement?: 'center' | 'bottom';
    /**
     * false — примітив дає лише портал, підкладку, Escape, пастку фокуса
     * й role="dialog", а рамку та відступи малює сам вміст. Потрібно там,
     * де вікно виглядає як список дій, а не як картка з шапкою.
     */
    chrome?: boolean;
    className?: string;
}

const sizes = {
    sm: 'max-w-sm',
    md: 'max-w-md',
    lg: 'max-w-2xl',
    xl: 'max-w-4xl',
};

/** Елементи, до яких можна дійти клавішею Tab. */
const FOCUSABLE =
    'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * Модальне вікно.
 *
 * До цього дванадцять компонентів самостійно винаходили портал з підкладкою
 * трьома різними способами, і жоден з них не закривався клавішею Escape,
 * не тримав фокус усередині й не повертав його назад. Для планшета в цеху
 * це означало глухий кут: закрити вікно можна було, лише влучивши пальцем
 * у маленький хрестик.
 *
 * Примітив написали ще у Фазі 4, але підключили рівно в одному місці —
 * решта так і лишилася на власних `fixed inset-0 z-[999999]`. Тепер сюди
 * переведені всі, а props `placement` і `chrome` існують саме для того,
 * щоб два несхожі вікна (шторка причин і кольорова картка складу) не
 * лишалися винятками «бо примітив не вміє».
 */
export const Modal: React.FC<ModalProps> = ({
    isOpen,
    onClose,
    title,
    description,
    children,
    footer,
    size = 'md',
    dismissible = true,
    placement = 'center',
    chrome = true,
    className = '',
}) => {
    const panelRef = useRef<HTMLDivElement>(null);
    const previouslyFocused = useRef<HTMLElement | null>(null);
    // useId, а не useRef(Math.random()).current: читати .current під час
    // рендера — порушення правил React (а компілятор React тут увімкнено),
    // і на сервері такий ідентифікатор не збігався б із клієнтським.
    const baseId = useId();
    const titleId = `${baseId}-title`;
    const descId = `${baseId}-desc`;

    const handleKeyDown = useCallback(
        (e: KeyboardEvent) => {
            if (e.key === 'Escape' && dismissible) {
                e.stopPropagation();
                onClose();
                return;
            }

            if (e.key !== 'Tab' || !panelRef.current) return;

            // Пастка фокуса: Tab не має випускати користувача у вміст
            // під вікном, який зараз недоступний.
            const items = Array.from(
                panelRef.current.querySelectorAll<HTMLElement>(FOCUSABLE),
            ).filter((el) => el.offsetParent !== null);

            if (items.length === 0) {
                e.preventDefault();
                return;
            }

            const first = items[0];
            const last = items[items.length - 1];

            if (e.shiftKey && document.activeElement === first) {
                e.preventDefault();
                last.focus();
            } else if (!e.shiftKey && document.activeElement === last) {
                e.preventDefault();
                first.focus();
            }
        },
        [dismissible, onClose],
    );

    useEffect(() => {
        if (!isOpen) return;

        previouslyFocused.current = document.activeElement as HTMLElement;

        // Сторінка під вікном не має прокручуватися разом з ним.
        const prevOverflow = document.body.style.overflow;
        document.body.style.overflow = 'hidden';

        document.addEventListener('keydown', handleKeyDown, true);

        // Фокус переносимо всередину, інакше клавіатура лишається
        // на кнопці, що відкрила вікно.
        const raf = requestAnimationFrame(() => {
            const target =
                panelRef.current?.querySelector<HTMLElement>(FOCUSABLE) ?? panelRef.current;
            target?.focus();
        });

        return () => {
            cancelAnimationFrame(raf);
            document.removeEventListener('keydown', handleKeyDown, true);
            document.body.style.overflow = prevOverflow;
            // Повертаємо фокус туди, звідки його забрали.
            previouslyFocused.current?.focus?.();
        };
    }, [isOpen, handleKeyDown]);

    if (!isOpen) return null;

    return createPortal(
        // Підкладка навмисно лишається неінтерактивною для клавіатури:
        // закриття з клавіатури — це Escape (обробляється вище), а дублювати
        // його ще й фокусованою підкладкою означало б додати у пастку фокуса
        // зайву зупинку, яку нічим не озвучити.
        // eslint-disable-next-line jsx-a11y/no-static-element-interactions
        <div
            // Підкладка описана тут, а не класом .modal-overlay у index.css.
            // Той клас був оголошений двічі — чисто в index.css і ще раз
            // у DirectorDashboard.scss з одинадцятьма !important, — тож
            // те саме вікно виглядало по-різному залежно від того, який
            // екран його відкрив.
            className={[
                'fixed inset-0 z-[999999] flex justify-center bg-[var(--p-overlay)] backdrop-blur-sm',
                placement === 'bottom' ? 'items-end p-4 pb-8' : 'items-center p-5',
            ].join(' ')}
            onMouseDown={(e) => {
                // Саме mousedown і саме по підкладці: інакше вікно закривалося б,
                // коли користувач почав виділяти текст усередині й відпустив
                // кнопку вже за межами панелі.
                if (dismissible && e.target === e.currentTarget) onClose();
            }}
        >
            <div
                ref={panelRef}
                role="dialog"
                aria-modal="true"
                aria-labelledby={title ? titleId : undefined}
                aria-describedby={description ? descId : undefined}
                tabIndex={-1}
                className={[
                    'animate-fade-in-up w-full outline-none',
                    sizes[size],
                    chrome
                        ? 'max-h-[90vh] overflow-y-auto rounded-3xl border border-line bg-surface shadow-2xl'
                        : '',
                    className,
                ]
                    .filter(Boolean)
                    .join(' ')}
            >
                {!chrome ? (
                    children
                ) : (
                    <>
                        {(title || dismissible) && (
                            <div className="flex items-start justify-between gap-4 border-b border-line px-6 py-5">
                                <div className="min-w-0">
                                    {title && (
                                        <h2 id={titleId} className="text-lg font-black tracking-tight text-ink">
                                            {title}
                                        </h2>
                                    )}
                                    {description && (
                                        <p id={descId} className="mt-1 text-sm text-ink-muted">
                                            {description}
                                        </p>
                                    )}
                                </div>

                                {dismissible && (
                                    <button
                                        type="button"
                                        onClick={onClose}
                                        aria-label="Закрити"
                                        className="-mr-1 flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink"
                                    >
                                        <span aria-hidden="true" className="text-xl leading-none">×</span>
                                    </button>
                                )}
                            </div>
                        )}

                        <div className="px-6 py-5 text-ink">{children}</div>

                        {footer && (
                            <div className="flex flex-wrap justify-end gap-3 border-t border-line px-6 py-4">
                                {footer}
                            </div>
                        )}
                    </>
                )}
            </div>
        </div>,
        document.body,
    );
};
