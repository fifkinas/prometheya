import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { StaffMember } from '@/api/admin.api';
import PeopleList from './PeopleList';

vi.mock('@/api/foreman.api', () => ({ foremanApi: { checkSession: vi.fn() } }));

const person = (id: number, name: string, over: Partial<StaffMember> = {}): StaffMember => ({
    id,
    unique_code: String(100 + id),
    full_name: name,
    specialization: 'solderer',
    system_role: 'worker',
    is_hidden: false,
    today_total: 0,
    today_output: 0,
    spec_order: id,
    ...over,
});

function renderList(workers: StaffMember[]) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <PeopleList workers={workers} selectedId={null} onSelect={() => undefined} />
        </QueryClientProvider>,
    );
}

/**
 * HR «Люди» is the one list that keeps the order partner («У-1»): the
 * programmer gives and takes his post, and has to find the card somewhere. He
 * stands after the staff, under a heading that says he is not one of them.
 */
describe('PeopleList and an outside partner', () => {
    it('lists him last, under «Зовнішні партнери»', () => {
        renderList([
            person(1, 'Андрієнко Партнер', { is_external: true, specialization: 'order_manager' }),
            person(2, 'Яковенко Паяльник'),
        ]);

        const names = screen
            .getAllByRole('button')
            .map((button) => within(button).queryByText(/Андрієнко|Яковенко/)?.textContent)
            .filter(Boolean);
        // Alphabetically he would be first; the staff comes first instead.
        expect(names).toEqual(['Яковенко Паяльник', 'Андрієнко Партнер']);
        expect(screen.getByRole('heading', { name: 'Зовнішні партнери' })).toBeInTheDocument();
    });

    it('draws no heading when there is no partner', () => {
        renderList([person(2, 'Яковенко Паяльник')]);

        expect(
            screen.queryByRole('heading', { name: 'Зовнішні партнери' }),
        ).not.toBeInTheDocument();
    });
});
