import { useEffect, useState, type ReactNode } from 'react';
import { ChevronLeft } from 'lucide-react';

import { Modal } from '@/components/ui';

interface SubScreenProps {
    /** What the screen is — its header and the dialog's name. */
    title: string;
    onClose: () => void;
    children: ReactNode;
}

/**
 * A card's full page on the phone («Р-27» pass 2): «Стіл», «Оплата» and the
 * instructions open over the cabinet with «Назад» at the top, the badge's own
 * full-screen pattern rather than a fifth item in the dock.
 *
 * It slides in from the right in 240 ms; under reduced motion it is simply
 * there. The header is glass because the page scrolls under it.
 */
export function SubScreen({ title, onClose, children }: SubScreenProps) {
    // One frame at the edge, then home: the transition needs a first paint to start from.
    const [entered, setEntered] = useState(false);
    useEffect(() => {
        const frame = window.requestAnimationFrame(() => setEntered(true));
        return () => window.cancelAnimationFrame(frame);
    }, []);

    return (
        <Modal isOpen onClose={onClose} placement="fullscreen" chrome={false} ariaLabel={title}>
            <div
                className={`flex min-h-dvh w-full flex-col bg-canvas motion-safe:transition-transform motion-safe:duration-[240ms] motion-safe:ease-swift ${
                    entered ? 'translate-x-0' : 'motion-safe:translate-x-full'
                }`}
            >
                <header className="sticky top-0 z-10 flex min-h-14 items-center gap-2 border-b border-glass-line bg-glass px-2 backdrop-blur-[14px] backdrop-saturate-[1.15]">
                    <button
                        type="button"
                        onClick={onClose}
                        className="inline-flex min-h-11 items-center gap-1.5 rounded-md pr-2.5 pl-1 text-base font-semibold text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                    >
                        <ChevronLeft size={20} aria-hidden="true" />
                        Назад
                    </button>
                    <h1 className="m-0 min-w-0 truncate text-[17px] font-bold text-ink">{title}</h1>
                </header>
                <div className="mx-auto flex w-full max-w-3xl flex-col gap-4 px-4 pt-2 pb-8">
                    {children}
                </div>
            </div>
        </Modal>
    );
}
