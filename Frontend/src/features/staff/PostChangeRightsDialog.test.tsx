import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import type { WorkerRights } from '@/api/admin.api';
import PostChangeRightsDialog, { type PostChangeRightsDialogProps } from './PostChangeRightsDialog';
import { rightsExceptions, rightsResetLine, type RightsException } from './rightsExceptions';

const EXCEPTIONS: RightsException[] = [
    { code: 'access_control_panel', label: 'Панель керування', kind: 'granted' },
    { code: 'view_own_logs', label: 'Бачити власні записи', kind: 'revoked' },
];

function renderDialog(overrides: Partial<PostChangeRightsDialogProps> = {}) {
    const props: PostChangeRightsDialogProps = {
        fullName: 'Тестовий Працівник',
        fromLabel: 'Паяльщик',
        toLabel: 'Зварювальник',
        isSelf: false,
        exceptions: EXCEPTIONS,
        onApply: vi.fn(),
        onKeep: vi.fn(),
        onCancel: vi.fn(),
        ...overrides,
    };
    render(<PostChangeRightsDialog {...props} />);
    return props;
}

/**
 * «К-N6», the owner's question 11 (11.09.2026), answered (a): the post change
 * names every personal exception that would go, the post's rights are the
 * default answer, and keeping the exceptions is the answer beside it.
 */
describe('PostChangeRightsDialog', () => {
    it('names both posts and each right that would go, with the matrix badge', () => {
        renderDialog();

        expect(screen.getByText('Змінити посаду?')).toBeInTheDocument();
        expect(
            screen.getByText(/Тестовий Працівник: Паяльщик → Зварювальник\./),
        ).toBeInTheDocument();
        expect(screen.getByText('Персональні винятки, які зникнуть (2):')).toBeInTheDocument();

        const list = within(screen.getByRole('list', { name: 'Персональні винятки' }));
        const rows = list.getAllByRole('listitem');
        expect(rows).toHaveLength(2);
        expect(rows[0]).toHaveTextContent('Панель керування');
        expect(rows[0]).toHaveTextContent('змінено вручну');
        expect(rows[1]).toHaveTextContent('Бачити власні записи');
        expect(rows[1]).toHaveTextContent('знято вручну');
    });

    it('puts the post’s rights first and as the one primary button', () => {
        renderDialog();

        const buttons = within(screen.getByRole('dialog'))
            .getAllByRole('button')
            // The × in the header is the Modal's own, not an answer.
            .filter((b) => b.textContent !== '');
        expect(buttons.map((b) => b.textContent)).toEqual([
            'Застосувати права посади',
            'Залишити персональні винятки',
            'Скасувати',
        ]);
        // The kit's primary variant is the accent fill; no other answer wears it.
        expect(buttons[0]).toHaveClass('bg-accent');
        expect(buttons[1]).not.toHaveClass('bg-accent');
        expect(buttons[2]).not.toHaveClass('bg-accent');
    });

    it('routes each answer to its own handler', async () => {
        const props = renderDialog();

        await userEvent.click(screen.getByRole('button', { name: 'Застосувати права посади' }));
        await userEvent.click(screen.getByRole('button', { name: 'Залишити персональні винятки' }));
        await userEvent.click(screen.getByRole('button', { name: 'Скасувати' }));

        expect(props.onApply).toHaveBeenCalledTimes(1);
        expect(props.onKeep).toHaveBeenCalledTimes(1);
        expect(props.onCancel).toHaveBeenCalledTimes(1);
    });

    it('offers no «keep» when there is nothing to keep', () => {
        renderDialog({ exceptions: [] });

        expect(
            screen.getByRole('button', { name: 'Застосувати права посади' }),
        ).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Залишити персональні винятки' }),
        ).not.toBeInTheDocument();
        expect(screen.queryByRole('list')).not.toBeInTheDocument();
    });

    it('offers both answers without a list when this viewer cannot read the rights', () => {
        renderDialog({ exceptions: null });

        expect(
            screen.getByRole('button', { name: 'Залишити персональні винятки' }),
        ).toBeInTheDocument();
        expect(screen.queryByRole('list')).not.toBeInTheDocument();
    });

    it('warns about your own session on your own dossier', () => {
        renderDialog({ isSelf: true });

        expect(
            screen.getByText(/Це ваш власний профіль — ваша сесія завершиться/),
        ).toBeInTheDocument();
    });
});

describe('rightsExceptions', () => {
    const rights = {
        granted: ['access_control_panel'],
        revoked: ['view_own_logs'],
        // A right dropped from the code, still sitting in the person's array.
        // It travels beside the two arrays and not inside them, because the
        // matrix has no row to badge — but the wipe takes it and the journal
        // counts it, so the list that names what goes has to reach it.
        unknown_overrides: { granted: ['zeta_unknown'], revoked: [] },
        all_permissions: [
            { code: 'view_own_logs', label: 'Бачити власні записи' },
            { code: 'access_control_panel', label: 'Панель керування' },
        ],
    } as unknown as WorkerRights;

    it('orders by the matrix and names a retired code by the code it is stored as', () => {
        expect(rightsExceptions(rights)).toEqual([
            { code: 'view_own_logs', label: 'Бачити власні записи', kind: 'revoked' },
            { code: 'access_control_panel', label: 'Панель керування', kind: 'granted' },
            { code: 'zeta_unknown', label: 'zeta_unknown', kind: 'granted' },
        ]);
    });
});

describe('rightsResetLine', () => {
    const base = { old_role: 'post_1', new_role: 'post_2', new_role_label: 'Зварювальник' };

    it('says the owner’s sentence when the exceptions were kept', () => {
        expect(rightsResetLine({ ...base, removed_overrides: 0, kept_overrides: 3 })).toBe(
            'Посада змінена: персональні винятки збережено (3)',
        );
    });

    it('says what was applied and how many went on the default answer', () => {
        expect(rightsResetLine({ ...base, removed_overrides: 2, kept_overrides: 0 })).toBe(
            'Застосовано права посади: Зварювальник, знято винятків: 2',
        );
        // An older server sends no `kept_overrides` at all.
        expect(rightsResetLine({ ...base, removed_overrides: 0 })).toBe(
            'Застосовано права посади: Зварювальник',
        );
    });
});
