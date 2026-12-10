import type { ComponentProps } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { DragEndEvent } from '@dnd-kit/core';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { directorApi, type BatteryConfig } from '@/api/director.api';
import { instructionsApi, SCOPE_MISSING, type InstructionSummary } from '@/api/instructions.api';
import { staffApi } from '@/api/staff.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

import InstructionsTab from './InstructionsTab';

/**
 * A drag cannot be performed in jsdom (no layout, so no pointer geometry), so
 * the real DndContext is kept and only its `onDragEnd` is caught on the way
 * in: the test then drops exactly as dnd-kit would report a drop.
 */
const dnd = vi.hoisted(() => ({ onDragEnd: undefined as ((e: DragEndEvent) => void) | undefined }));

vi.mock('@dnd-kit/core', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@dnd-kit/core')>();
    function CapturingDndContext(props: ComponentProps<typeof actual.DndContext>) {
        dnd.onDragEnd = (event) => props.onDragEnd?.(event);
        return <actual.DndContext {...props} />;
    }
    return { ...actual, DndContext: CapturingDndContext };
});

function row(
    id: number,
    title: string,
    spec_code: string | null,
    battery_id: number | null,
): InstructionSummary {
    return {
        id,
        title,
        kind: 'process',
        spec_code,
        battery_id,
        display_order: id,
        is_published: true,
        created_at: '2026-09-11T08:00:00+00:00',
        updated_at: '2026-09-11T08:00:00+00:00',
        media: [],
    };
}

function renderTab() {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={client}>
            <ToastProvider>
                <ConfirmProvider>
                    <InstructionsTab />
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.restoreAllMocks();
    dnd.onDragEnd = undefined;
    vi.spyOn(staffApi, 'getSpecializations').mockResolvedValue({
        posts: [
            { value: 'welder', label: 'Зварник' },
            { value: 'solderer', label: 'Паяльщик' },
        ],
    });
    vi.spyOn(directorApi, 'getBatteries').mockResolvedValue([
        { id: 12, name: '4S2P 21700' } as BatteryConfig,
    ]);
});

describe('InstructionsTab', () => {
    it('refuses a new instruction filed under neither a post nor an article', async () => {
        vi.spyOn(instructionsApi, 'list').mockResolvedValue([]);
        const create = vi.spyOn(instructionsApi, 'create');
        const user = userEvent.setup();
        renderTab();

        await user.click(await screen.findByRole('button', { name: /Нова інструкція/ }));
        await user.type(screen.getByLabelText('Назва'), 'Заміна електрода');
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(SCOPE_MISSING);
        expect(create).not.toHaveBeenCalled();

        // With a post chosen the same form goes through, filed under it.
        create.mockResolvedValue({ ...row(9, 'Заміна електрода', 'welder', null), body_md: '' });
        vi.spyOn(instructionsApi, 'get').mockResolvedValue({
            ...row(9, 'Заміна електрода', 'welder', null),
            body_md: '',
        });
        await user.selectOptions(screen.getByLabelText('Посада'), 'welder');
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
        expect(create.mock.calls[0]?.[0]).toMatchObject({
            title: 'Заміна електрода',
            spec_code: 'welder',
            battery_id: null,
            is_published: false,
        });
    });

    it("sends one PUT /order with the chosen list's ids after a drop", async () => {
        vi.spyOn(instructionsApi, 'list').mockResolvedValue([
            row(1, 'Підготовка стрічки', 'welder', null),
            row(2, 'Налаштування апарата', 'welder', null),
            row(4, 'Паяння балансира', 'solderer', null),
            row(3, 'Контроль зварної точки', 'welder', 12),
        ]);
        const reorder = vi.spyOn(instructionsApi, 'reorder').mockResolvedValue({
            status: 'success',
        });
        const user = userEvent.setup();
        renderTab();

        // The whole list offers no handles: an order is one list's.
        expect(await screen.findByText('Підготовка стрічки')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /^Перетягнути/ })).toBeNull();

        await user.selectOptions(screen.getByLabelText('Список'), 'spec:welder');
        expect(screen.getAllByRole('button', { name: /^Перетягнути/ })).toHaveLength(3);
        expect(screen.queryByText('Паяння балансира')).toBeNull();

        act(() => {
            dnd.onDragEnd?.({ active: { id: 1 }, over: { id: 3 } } as unknown as DragEndEvent);
        });

        await waitFor(() => expect(reorder).toHaveBeenCalledTimes(1));
        expect(reorder).toHaveBeenCalledWith([2, 3, 1]);
    });
});
