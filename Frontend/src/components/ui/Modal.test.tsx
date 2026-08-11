import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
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

    it('locks page scrolling underneath and restores it on close', async () => {
        const user = userEvent.setup();
        render(<Harness />);

        await user.click(screen.getByText('Відкрити'));
        expect(document.body.style.overflow).toBe('hidden');

        await user.keyboard('{Escape}');
        expect(document.body.style.overflow).not.toBe('hidden');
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

    it('has no accessibility violations', async () => {
        const { baseElement } = render(
            <Modal isOpen onClose={() => {}} title="Розрахунок ЗП" description="Ставки">
                <input aria-label="Від" />
            </Modal>,
        );
        await expectNoA11yViolations(baseElement);
    });
});
