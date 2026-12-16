import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { Modal } from './Modal';
import { expectNoA11yViolations } from '@/test/a11y';

function Harness({ dismissible = true }: { dismissible?: boolean }) {
    const [open, setOpen] = useState(false);
    return (
        <>
            <button onClick={() => setOpen(true)}>Відкрити</button>
            <Modal
                isOpen={open}
                onClose={() => setOpen(false)}
                title="Розрахунок ЗП"
                dismissible={dismissible}
                footer={<button>Зберегти</button>}
            >
                <input aria-label="Від" />
                <input aria-label="До" />
            </Modal>
        </>
    );
}

describe('Modal', () => {
    it('renders nothing while closed', () => {
        render(
            <Modal isOpen={false} onClose={() => {}} title="Тест">
                вміст
            </Modal>,
        );
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('announces itself to a screen reader as a named dialog', () => {
        render(
            <Modal isOpen onClose={() => {}} title="Розрахунок ЗП">
                вміст
            </Modal>,
        );

        const dialog = screen.getByRole('dialog');
        expect(dialog).toHaveAttribute('aria-modal', 'true');
        expect(dialog).toHaveAccessibleName('Розрахунок ЗП');
    });

    it('closes on Escape', async () => {
        // Eleven dialogs out of twelve drew their own backdrop and did not
        // react to Escape at all. On a tablet in the shop that meant the only
        // way out was hitting a small close cross with a finger.
        const user = userEvent.setup();
        render(<Harness />);

        await user.click(screen.getByText('Відкрити'));
        expect(screen.getByRole('dialog')).toBeInTheDocument();

        await user.keyboard('{Escape}');
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('does not close on Escape when dismissible=false', async () => {
        const user = userEvent.setup();
        render(<Harness dismissible={false} />);

        await user.click(screen.getByText('Відкрити'));
        await user.keyboard('{Escape}');

        expect(screen.getByRole('dialog')).toBeInTheDocument();
    });

    it('moves focus inside the dialog', async () => {
        const user = userEvent.setup();
        render(<Harness />);

        await user.click(screen.getByText('Відкрити'));

        expect(screen.getByRole('dialog')).toContainElement(document.activeElement as HTMLElement);
    });

    it('traps focus: Tab from the last element goes to the first', async () => {
        const user = userEvent.setup();
        render(<Harness />);
        await user.click(screen.getByText('Відкрити'));

        const dialog = screen.getByRole('dialog');
        const focusable = Array.from(dialog.querySelectorAll<HTMLElement>('button, input'));
        focusable[focusable.length - 1]!.focus();

        await user.tab();

        expect(dialog).toContainElement(document.activeElement as HTMLElement);
    });

    it('Shift+Tab from the first element does not escape the dialog', async () => {
        const user = userEvent.setup();
        render(<Harness />);
        await user.click(screen.getByText('Відкрити'));

        const dialog = screen.getByRole('dialog');
        dialog.querySelector<HTMLElement>('button, input')!.focus();

        await user.tab({ shift: true });

        expect(dialog).toContainElement(document.activeElement as HTMLElement);
    });

    it('returns focus to the button that opened it', async () => {
        const user = userEvent.setup();
        render(<Harness />);

        const opener = screen.getByText('Відкрити');
        await user.click(opener);
        await user.keyboard('{Escape}');

        expect(document.activeElement).toBe(opener);
    });

    it('a backdrop click closes it, a panel click does not', async () => {
        const onClose = vi.fn();
        render(
            <Modal isOpen onClose={onClose} title="Тест">
                вміст
            </Modal>,
        );

        const dialog = screen.getByRole('dialog');
        await userEvent.setup().click(dialog);
        expect(onClose).not.toHaveBeenCalled();

        await userEvent.setup().click(dialog.parentElement!);
        expect(onClose).toHaveBeenCalledTimes(1);
    });

    it('locks page scrolling on <html> and leaves <body> alone', async () => {
        const user = userEvent.setup();
        render(<Harness />);
        const html = document.documentElement;

        await user.click(screen.getByText('Відкрити'));
        expect(html).toHaveClass('dialog-open');
        // An overflow on <body> made it a scroll container that never scrolls,
        // and every sticky bar of the page rode away with it (16.12.2026).
        expect(document.body.getAttribute('style') ?? '').toBe('');

        await user.keyboard('{Escape}');
        expect(html).not.toHaveClass('dialog-open');
        expect(document.body.getAttribute('style') ?? '').toBe('');
    });

    it('keeps the lock until the last of two dialogs closes, whichever closes first', () => {
        function Two({ first, second }: { first: boolean; second: boolean }) {
            return (
                <>
                    <Modal isOpen={first} onClose={() => {}} title="Досьє">
                        вміст
                    </Modal>
                    <Modal isOpen={second} onClose={() => {}} title="Підтвердження">
                        вміст
                    </Modal>
                </>
            );
        }
        const html = document.documentElement;
        const { rerender } = render(<Two first second={false} />);
        rerender(<Two first second />);
        expect(html).toHaveClass('dialog-open');

        // The one opened first closes first: the other still stands over the page.
        rerender(<Two first={false} second />);
        expect(html).toHaveClass('dialog-open');

        rerender(<Two first={false} second={false} />);
        expect(html).not.toHaveClass('dialog-open');
        expect(document.body.getAttribute('style') ?? '').toBe('');
    });

    it('a parent unmounted with its child still open leaves the page unlocked', () => {
        // The child opens after its parent, as a confirm over the dossier does;
        // the parent's cleanup then runs before the child's. A save-and-restore
        // per dialog left the child's saved «hidden» on the page for good.
        function Nested({ shown, child }: { shown: boolean; child: boolean }) {
            if (!shown) return null;
            return (
                <Modal isOpen onClose={() => {}} title="Досьє">
                    <Modal isOpen={child} onClose={() => {}} title="Підтвердження">
                        вміст
                    </Modal>
                </Modal>
            );
        }
        const html = document.documentElement;
        const { rerender } = render(<Nested shown child={false} />);
        rerender(<Nested shown child />);
        expect(screen.getAllByRole('dialog')).toHaveLength(2);
        expect(html).toHaveClass('dialog-open');

        rerender(<Nested shown={false} child />);
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        expect(html).not.toHaveClass('dialog-open');
        expect(document.body.getAttribute('style') ?? '').toBe('');
    });

    it('chrome={false} drops the header but keeps the dialog role', () => {
        render(
            <Modal isOpen onClose={() => {}} chrome={false}>
                <div>Власна картка</div>
            </Modal>,
        );

        expect(screen.getByRole('dialog')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Закрити' })).not.toBeInTheDocument();
        expect(screen.getByText('Власна картка')).toBeInTheDocument();
    });

    it('placement="bottom" pins the dialog to the bottom', () => {
        render(
            <Modal isOpen onClose={() => {}} placement="bottom" title="Причина">
                вміст
            </Modal>,
        );

        const overlay = screen.getByRole('dialog').parentElement!;
        expect(overlay.className).toContain('items-end');
    });

    it('placement="fullscreen" takes the whole screen, no gutter and no width cap', () => {
        render(
            <Modal
                isOpen
                onClose={() => {}}
                placement="fullscreen"
                chrome={false}
                ariaLabel="Бейдж"
            >
                вміст
            </Modal>,
        );

        const dialog = screen.getByRole('dialog');
        expect(dialog).toHaveAccessibleName('Бейдж');
        expect(dialog.className).toContain('h-dvh');
        expect(dialog.className).not.toContain('max-w-');
        expect(dialog.parentElement!.className).not.toMatch(/\bp-\d/);
    });

    it('placement="dock" stands on the phone dock and leaves it in view («Р-27d» 3d-5)', () => {
        render(
            <Modal isOpen onClose={() => {}} placement="dock" chrome={false} ariaLabel="Ще">
                вміст
            </Modal>,
        );

        const dialog = screen.getByRole('dialog');
        const overlay = dialog.parentElement!;
        expect(dialog).toHaveAccessibleName('Ще');
        expect(dialog.className).not.toContain('max-w-');
        expect(overlay.className).toContain('items-end');
        expect(overlay.className).toContain(
            'bottom-[calc(var(--panel-dock-h)+env(safe-area-inset-bottom))]',
        );
        expect(overlay.className).not.toContain('inset-0');
        expect(overlay.className).not.toMatch(/\bp-\d/);
    });

    it('has no accessibility violations', async () => {
        const { baseElement } = render(
            <Modal isOpen onClose={() => {}} title="Розрахунок ЗП" description="Ставки">
                <input aria-label="Від" />
            </Modal>,
        );
        await expectNoA11yViolations(baseElement);
    });
});

/**
 * «Модалки страдают, лагают» — the owner, 19.08.2026.
 *
 * Two things were happening under an open dialog and neither should have been.
 * The page was still fully interactive and still in the accessibility tree, so
 * a screen reader read the fifty cards behind the dossier as though they were
 * part of it; and the backdrop blurred every one of them, every frame. The
 * blur is gone, and the page beneath is inert while a dialog stands over it.
 */
describe('Modal and the page beneath it', () => {
    /** The app root, which is what Modal freezes. RTL renders beside it. */
    function appRoot() {
        const root = document.createElement('div');
        root.id = 'root';
        document.body.appendChild(root);
        return root;
    }

    afterEach(() => document.getElementById('root')?.remove());

    it('freezes the app root while it is open, and lets it go afterwards', async () => {
        const user = userEvent.setup();
        const root = appRoot();
        render(<Harness />);

        expect(root.hasAttribute('inert')).toBe(false);

        await user.click(screen.getByText('Відкрити'));
        expect(root.hasAttribute('inert')).toBe(true);

        await user.keyboard('{Escape}');
        expect(root.hasAttribute('inert')).toBe(false);
    });

    // Dialogs nest: the dossier opens the photo lightbox on top of itself.
    // Escape must peel one layer, not the whole stack — both dialogs used to
    // listen on document with capture, so one keypress closed the lightbox
    // AND the dossier under it (owner, 28.08.2026, «фото не открывается»:
    // it opened and everything vanished together).
    it('Escape closes only the dialog on top of the stack', async () => {
        const user = userEvent.setup();
        const closeOuter = vi.fn();
        const closeInner = vi.fn();
        render(
            <>
                <Modal isOpen onClose={closeOuter} title="Досьє">
                    досьє
                </Modal>
                <Modal isOpen onClose={closeInner} title="Фото">
                    фото
                </Modal>
            </>,
        );

        await user.keyboard('{Escape}');

        expect(closeInner).toHaveBeenCalledTimes(1);
        expect(closeOuter).not.toHaveBeenCalled();
    });

    // And once the top one is gone, Escape reaches the one beneath it.
    it('Escape reaches the dialog beneath after the top one closes', async () => {
        const user = userEvent.setup();
        const closeOuter = vi.fn();
        const both = (innerOpen: boolean) => (
            <>
                <Modal isOpen onClose={closeOuter} title="Досьє">
                    досьє
                </Modal>
                <Modal isOpen={innerOpen} onClose={() => {}} title="Фото">
                    фото
                </Modal>
            </>
        );
        const { rerender } = render(both(true));

        rerender(both(false));
        await user.keyboard('{Escape}');

        expect(closeOuter).toHaveBeenCalledTimes(1);
    });

    // Dialogs nest: the dossier opens a confirmation on top of itself. The
    // page comes back when the LAST one closes, not the first.
    it('stays frozen when a nested dialog closes over an open one', () => {
        const root = appRoot();
        const both = (innerOpen: boolean) => (
            <>
                <Modal isOpen onClose={() => {}} title="Досьє">
                    досьє
                </Modal>
                <Modal isOpen={innerOpen} onClose={() => {}} title="Підтвердження">
                    точно?
                </Modal>
            </>
        );
        const { rerender } = render(both(true));
        expect(root.hasAttribute('inert')).toBe(true);

        rerender(both(false));

        expect(root.hasAttribute('inert')).toBe(true);
    });
});

/**
 * «Та панель не адаптирована под телефон» — the owner, 29.08.2026, about the
 * trainee prompt. The prompt's own content is three lines; the width it was
 * losing came from here, and so it is spent by every dialog in the product.
 *
 * Each of these paddings is charged twice, once per side. Backdrop 5 plus
 * chrome 6 took 88px of a 390px screen before any content began. Below `sm`
 * they drop to 3 and 4 — 56px — and above it nothing changes at all, which is
 * the half these tests exist to hold: the dossier and «Розрахунок ЗП» on a
 * desktop must look exactly as they did.
 */
describe('Modal gives a phone its width back', () => {
    const chromeOf = (part: 'header' | 'body' | 'footer') => {
        const dialog = screen.getByRole('dialog');
        const at = { header: 0, body: 1, footer: 2 }[part];
        return dialog.children[at] as HTMLElement;
    };

    it('halves the gutter on a phone and restores it from sm up', () => {
        render(
            <Modal isOpen onClose={() => {}} title="Стажування закінчилось">
                вміст
            </Modal>,
        );

        const backdrop = screen.getByRole('dialog').parentElement!;
        expect(backdrop).toHaveClass('p-3', 'sm:p-5');
    });

    it('applies the same narrowing to all three bands of the chrome', () => {
        // Header, body and footer, because a dialog whose body pulled in while
        // its header did not is a misaligned title on every phone.
        render(
            <Modal
                isOpen
                onClose={() => {}}
                title="Стажування закінчилось"
                footer={<button>Підтвердити посаду</button>}
            >
                вміст
            </Modal>,
        );

        for (const part of ['header', 'body', 'footer'] as const) {
            expect(chromeOf(part)).toHaveClass('px-4', 'sm:px-6');
        }
    });

    it('leaves the gutter of the bottom sheet alone', () => {
        // The sheet is a tablet shape and the space under it is thumb reach,
        // not decoration — the one placement this change must not touch.
        render(
            <Modal isOpen onClose={() => {}} placement="bottom" title="Причина відсутності">
                вміст
            </Modal>,
        );

        expect(screen.getByRole('dialog').parentElement).toHaveClass('p-4', 'pb-8');
    });
});
