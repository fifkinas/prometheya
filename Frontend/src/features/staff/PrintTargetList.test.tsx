import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ComponentProps, ReactNode } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '@/components/ui';
import type { WorkerInfo } from '@/types';
import PrintTargetList from './PrintTargetList';
import { clampAmount, printRoleOf, roleHint } from './printTargets';

/**
 * «К-N8» (owner, 11.09.2026, question 13 (a)): the senior's print picker is a
 * list of faces, names and numbers, searchable by either of the last two, and
 * it chooses whom to print for without offering to change anybody's post.
 *
 * These cases were `PrintPanel.test.tsx`'s until «Л-1» (12.09.2026) moved the
 * picker into its own file, because the cabinet's «Друк» tab mounts the same
 * one. They test the list alone now; what the panel does with a pick stayed
 * behind in `PrintPanel.test.tsx`.
 */

const welder = (overrides: Partial<WorkerInfo> & Pick<WorkerInfo, 'id'>): WorkerInfo => ({
    unique_code: '',
    full_name: '',
    system_role: 'post_12',
    specialization: 'welder',
    is_hidden: false,
    spec_order: 3,
    photo_version: null,
    print_role: 'welder',
    ...overrides,
});

// A senior welder's roster, in the order the server happens to send it — not
// the order the list must draw.
const ROSTER: WorkerInfo[] = [
    welder({ id: 5, unique_code: '014', full_name: 'Петренко Іван', photo_version: 3 }),
    welder({ id: 7, unique_code: '031', full_name: 'Шевчук Андрій' }),
    welder({ id: 6, unique_code: '027', full_name: 'Іваненко Олена' }),
    welder({ id: 8, unique_code: '040', full_name: 'Коваль Марія', is_hidden: true }),
    // Management: a lower post rank than the welders and a name that sorts
    // after all of them, so only `compareWorkers` puts this row first. No
    // `can_print_for` on the fixture, which is the roster of somebody who may
    // print for everyone — on a senior's the server flags this row false and
    // the list drops it, which is «Р-2»'s own block at the end of this file.
    welder({
        id: 9,
        unique_code: '052',
        full_name: 'Ярошенко Богдан',
        specialization: 'shift_supervisor',
        system_role: 'shift_lead',
        spec_order: 1,
        print_role: null,
    }),
];

function renderList(over: Partial<ComponentProps<typeof PrintTargetList>> = {}) {
    const onSelect = vi.fn();
    const onRetry = vi.fn();
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    const view = render(
        <PrintTargetList
            workers={ROSTER}
            loadError={null}
            onRetry={onRetry}
            selectedCode=""
            onSelect={onSelect}
            error={null}
            {...over}
        />,
        { wrapper },
    );
    return { ...view, onSelect, onRetry };
}

const searchBox = () =>
    screen.getByLabelText('Пошук працівника за прізвищем або табельним номером');
// The rows themselves. Since «Р-11» a row holds two controls where there is a
// photograph — the face, which opens it full screen, and the rest of the row,
// which picks the person — so «the buttons in the list» is no longer the same
// thing as «the people in the list». Selecting buttons are the ones whose name
// carries the payroll number.
const rows = () => within(screen.getByRole('list', { name: 'Працівник' })).getAllByRole('listitem');
const cards = () =>
    within(screen.getByRole('list', { name: 'Працівник' })).getAllByRole('button', { name: /№/ });
const card = (name: RegExp) =>
    screen.getByRole('button', { name: new RegExp(`${name.source}.*№`) });
const rowOf = (name: RegExp) => card(name).closest('li') as HTMLElement;

describe('the worker list in the print picker', () => {
    it('draws a face, the full name and the number for everybody on the roster', () => {
        renderList();

        // compareWorkers: the post's rank first, so the shift supervisor
        // leads although «Я» is the last letter; then the surname with the
        // 'uk' locale, «І» before «П» before «Ш». Not the order the roster
        // arrived in, and not the name-only sort the dropdown used. The
        // hidden person is not a row.
        expect(cards().map((c) => within(c).getByText(/№/).textContent)).toEqual([
            '№ 052',
            '№ 027',
            '№ 014',
            '№ 031',
        ]);
        expect(screen.queryByRole('button', { name: /Коваль/ })).not.toBeInTheDocument();

        // The photograph where there is one, initials where there is not.
        expect(rowOf(/Петренко Іван/).querySelector('img')).toHaveAttribute(
            'src',
            '/api/v1/workers/5/photo?size=thumb&v=3',
        );
        expect(rowOf(/Іваненко Олена/).querySelector('img')).toBeNull();
        expect(within(rowOf(/Іваненко Олена/)).getByText('ІО')).toBeInTheDocument();
    });

    it('narrows by the name, whatever the case', async () => {
        const user = userEvent.setup();
        renderList();

        await user.type(searchBox(), 'петр');

        expect(cards()).toHaveLength(1);
        expect(cards()[0]).toHaveAccessibleName(/Петренко Іван/);
    });

    it('narrows by the number, typed bare or as it is printed', async () => {
        const user = userEvent.setup();
        renderList();

        await user.type(searchBox(), '027');
        expect(cards()).toHaveLength(1);
        expect(cards()[0]).toHaveAccessibleName(/Іваненко Олена/);

        await user.clear(searchBox());
        await user.type(searchBox(), '№ 031');
        expect(cards()).toHaveLength(1);
        expect(cards()[0]).toHaveAccessibleName(/Шевчук Андрій/);
    });

    it('says what to try when nothing matches', async () => {
        const user = userEvent.setup();
        renderList();

        await user.type(searchBox(), '999');

        expect(screen.queryByRole('list', { name: 'Працівник' })).not.toBeInTheDocument();
        expect(
            screen.getByText('Нікого не знайдено. Спробуйте частину прізвища або табельний номер.'),
        ).toBeInTheDocument();
    });

    it('says who adds people when the roster is empty', () => {
        renderList({ workers: [] });

        expect(
            screen.getByText(
                'У списку ще нікого немає. Працівників додає бригадир або відділ кадрів.',
            ),
        ).toBeInTheDocument();
    });

    it('says the load failed, in the server’s words, and asks again on a tap', async () => {
        const user = userEvent.setup();
        const { onRetry } = renderList({
            workers: undefined,
            loadError: new Error('Недостатньо прав'),
        });

        expect(
            screen.getByText('Список працівників не завантажився: Недостатньо прав'),
        ).toBeInTheDocument();
        // Not «nobody has been added»: the people are there, the request failed.
        expect(screen.queryByText(/У списку ще нікого немає/)).not.toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Спробувати ще раз' }));

        expect(onRetry).toHaveBeenCalledTimes(1);
    });

    it('does not call the roster empty before it has arrived', () => {
        renderList({ workers: undefined });

        expect(screen.queryByText(/У списку ще нікого немає/)).not.toBeInTheDocument();
        expect(screen.queryByRole('list', { name: 'Працівник' })).not.toBeInTheDocument();
    });
});

describe('picking a card', () => {
    it('reports the person on it and marks the row', async () => {
        const user = userEvent.setup();
        const { onSelect, rerender } = renderList();

        await user.click(card(/Шевчук Андрій/));
        expect(onSelect).toHaveBeenCalledWith('031');

        rerender(
            <PrintTargetList
                workers={ROSTER}
                loadError={null}
                onRetry={vi.fn()}
                selectedCode="031"
                onSelect={onSelect}
                error={null}
            />,
        );
        expect(card(/Шевчук Андрій/)).toHaveAttribute('aria-pressed', 'true');
        expect(card(/Петренко Іван/)).toHaveAttribute('aria-pressed', 'false');
    });

    it('takes Enter in the search as picking the only match', async () => {
        const user = userEvent.setup();
        const { onSelect } = renderList();

        await user.type(searchBox(), '014{Enter}');

        expect(onSelect).toHaveBeenCalledWith('014');
    });

    it('leaves the choice to a tap while more than one row is on screen', async () => {
        const user = userEvent.setup();
        const { onSelect } = renderList();

        await user.type(searchBox(), '0{Enter}');

        expect(onSelect).not.toHaveBeenCalled();
    });

    it('is reachable from the keyboard', async () => {
        const user = userEvent.setup();
        const { onSelect } = renderList();

        searchBox().focus();
        await user.tab();
        expect(card(/Ярошенко Богдан/)).toHaveFocus();
        await user.keyboard('{Enter}');
        expect(onSelect).toHaveBeenCalledWith('052');
    });

    it('keeps naming the person picked when a search hides his card', async () => {
        const user = userEvent.setup();
        renderList({ selectedCode: '031' });

        await user.type(searchBox(), '027');

        // His card is filtered out, and whoever mounted this list still prints
        // for him, so the picker says who that is.
        expect(screen.queryByRole('button', { name: /Шевчук Андрій/ })).not.toBeInTheDocument();
        expect(screen.getByText(/Обрано:/)).toHaveTextContent('Обрано: Шевчук Андрій, № 031');
    });

    it('gives the picker one button per person and nothing else to press', async () => {
        const user = userEvent.setup();
        renderList();

        // Four people, four rows, four selecting buttons, each named by the
        // person on it. A pencil on a row, a control beside the picked line or
        // a row turned into a link to the dossier would each break this. The
        // one face on this roster adds a second button to ITS row and nothing
        // else does — «Р-11» below is where that button is tested.
        const picker = screen.getByRole('group', { name: 'Працівник' });
        const ROWS: [string, string][] = [
            ['Ярошенко Богдан', '052'],
            ['Іваненко Олена', '027'],
            ['Петренко Іван', '014'],
            ['Шевчук Андрій', '031'],
        ];
        expect(rows()).toHaveLength(ROWS.length);
        expect(within(picker).getAllByRole('button')).toHaveLength(ROWS.length + 1);
        const picked = cards();
        ROWS.forEach(([name, code], i) => {
            expect(picked[i]).toHaveAccessibleName(new RegExp(`${name}.*№ ${code}`));
        });

        await user.click(card(/Петренко Іван/));

        // The tap picks, and that is the whole of what it does: no dossier
        // opens and the picker grew no control.
        expect(within(picker).getAllByRole('button')).toHaveLength(ROWS.length + 1);
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        // The «ПІБ — № код» dropdown is gone and nothing took its place.
        expect(screen.queryByRole('combobox', { name: 'Працівник' })).not.toBeInTheDocument();
    });

    it('shows the refusal it is handed, where a screen reader will hear it', () => {
        renderList({ error: 'Оберіть працівника' });

        expect(screen.getByRole('alert')).toHaveTextContent('Оберіть працівника');
    });
});

/**
 * The three pure answers that travel with the picker («Л-1»). They live beside
 * it because the two screens that mount it are exactly the two that ask for a
 * run length and a sticker series, and a second copy of either rule is a copy
 * that goes stale.
 */
describe('what the picker knows about a run and a sticker', () => {
    it('holds a run between one and a thousand, whatever was typed', () => {
        expect(clampAmount('')).toBe(1);
        expect(clampAmount('0')).toBe(1);
        expect(clampAmount('abc')).toBe(1);
        expect(clampAmount('12')).toBe(12);
        expect(clampAmount('5000')).toBe(1000);
        expect(clampAmount('1 2')).toBe(12);
    });

    it('reads the post’s suggestion only when it is one of the two series', () => {
        expect(printRoleOf(ROSTER[0])).toBe('welder');
        expect(printRoleOf(welder({ id: 1, print_role: 'solderer' }))).toBe('solderer');
        // A post the dictionary gained this afternoon says nothing, and an
        // unknown string is not a series the printer would accept.
        expect(printRoleOf(welder({ id: 2, print_role: null }))).toBeNull();
        expect(printRoleOf(welder({ id: 3, print_role: 'packer' }))).toBeNull();
        expect(printRoleOf(undefined)).toBeNull();
    });

    it('says where the value came from, and always who changes a post', () => {
        expect(roleHint(null, false)).toBe('Посаду змінює бригадир або відділ кадрів.');
        expect(roleHint('welder', true)).toContain('Роль підставлено з посади - «Зварник».');
        expect(roleHint('solderer', true)).toContain('Роль підставлено з посади - «Паяльщик».');
        expect(roleHint(null, true)).toContain('Посада не каже, яка це етикетка.');
        // The standing sentence is the last one in all three cases.
        for (const hint of [
            roleHint(null, false),
            roleHint('welder', true),
            roleHint(null, true),
        ]) {
            expect(hint).toContain('Посаду змінює бригадир або відділ кадрів.');
        }
    });
});

/**
 * «Р-2», the owner on 20.09.2026:
 * «старший паяльщик может распечатать только паяльщикам или себе».
 *
 * The roster this list is built from is the attendance roster, and that one
 * carries management on purpose — somebody has to be able to mark the
 * director's day (owner, 19.08.2026). So the server flags each row with
 * whether THIS caller may print for it, and the list draws the flag rather
 * than second-guessing the reach it cannot see.
 */
describe('PrintTargetList and whom the caller may print for', () => {
    it('drops a row the server says this caller may not print for', () => {
        renderList({
            workers: [
                welder({ id: 5, unique_code: '014', full_name: 'Петренко Іван' }),
                welder({
                    id: 9,
                    unique_code: '052',
                    full_name: 'Ярошенко Богдан',
                    specialization: 'shift_supervisor',
                    can_print_for: false,
                }),
            ],
        });

        expect(screen.getByText('Петренко Іван')).toBeInTheDocument();
        expect(screen.queryByText('Ярошенко Богдан')).not.toBeInTheDocument();
    });

    it('keeps a row an older server says nothing about', () => {
        // A bundle running against a server without the flag would otherwise
        // show an empty picker and send the senior to HR for people who are
        // already there.
        renderList({
            workers: [welder({ id: 5, unique_code: '014', full_name: 'Петренко Іван' })],
        });

        expect(screen.getByText('Петренко Іван')).toBeInTheDocument();
    });

    it('keeps every row of a whole-plant roster', () => {
        renderList({
            workers: [
                welder({
                    id: 5,
                    unique_code: '014',
                    full_name: 'Петренко Іван',
                    can_print_for: true,
                }),
                welder({
                    id: 9,
                    unique_code: '052',
                    full_name: 'Ярошенко Богдан',
                    specialization: 'shift_supervisor',
                    can_print_for: true,
                }),
            ],
        });

        expect(screen.getByText('Петренко Іван')).toBeInTheDocument();
        expect(screen.getByText('Ярошенко Богдан')).toBeInTheDocument();
    });
});

/**
 * «Р-11» (the owner, 20.09.2026, item #17). A senior printing for one of his
 * welders reads a 48px thumbnail, and on a roster holding two people of the
 * same surname that is not enough to be sure before a sticker goes out under
 * the wrong payroll number. The face opens full screen — as it already did in
 * the dossier — and it had to become a button of its own beside the row,
 * because a button inside a button is markup no keyboard resolves.
 */
describe('the face on a row', () => {
    it('opens the photograph full screen without picking the person', async () => {
        const user = userEvent.setup();
        const { onSelect } = renderList();

        await user.click(screen.getByRole('button', { name: 'Фото: Петренко Іван' }));

        const dialog = await screen.findByRole('dialog');
        expect(within(dialog).getByRole('img', { name: 'Фото: Петренко Іван' })).toHaveAttribute(
            'src',
            '/api/v1/workers/5/photo?size=full&v=3',
        );
        expect(onSelect).not.toHaveBeenCalled();
    });

    it('offers nothing to press where there is no photograph', () => {
        // An initials circle has nothing to enlarge, and a button over it would
        // promise one.
        renderList();

        expect(
            screen.queryByRole('button', { name: 'Фото: Іваненко Олена' }),
        ).not.toBeInTheDocument();
    });

    it('still picks the person when the row itself is tapped', async () => {
        const user = userEvent.setup();
        const { onSelect } = renderList();

        await user.click(card(/Петренко Іван/));

        expect(onSelect).toHaveBeenCalledWith('014');
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
});
