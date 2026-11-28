/**
 * The agent's own update on «Пристрої» («ПГ-6b», P-175 D12).
 *
 * What is pinned: every state reads its sentence of D12, word for word; the
 * button «Оновити зараз» stands only on a PC that waits and is online; a
 * refused press says the server's sentence beside the button and the line
 * stays as it was (invariant 29); the hold and the switch send what they say;
 * and a build with no signature says so once, above the PCs, instead of a
 * switch that would switch nothing.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import {
    AgentReleaseSchema,
    AgentUpdateSchema,
    devicesApi,
    type AgentRelease,
    type AgentUpdate,
} from '@/api/devices.api';

import { AgentUpdateLine, AgentUpdatesStrip } from './AgentUpdate';

vi.mock('@/api/devices.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/devices.api')>();
    return {
        ...actual,
        devicesApi: { updateAgent: vi.fn(), setUpdateHold: vi.fn(), setAgentUpdates: vi.fn() },
    };
});

const NOW = 'Оновити зараз';
const HOLD = 'Не оновлювати цей ПК';
const SWITCH = 'Оновлювати агентів самостійно, коли стіл вільний';
// 28.11.2026 14:05 in Kyiv.
const AT = '2026-11-28T12:05:00Z';

function release(over: Partial<AgentRelease> = {}): AgentRelease {
    return AgentReleaseSchema.parse({
        version: '1.4',
        signed: true,
        auto: true,
        canary_id: null,
        canary_name: 'Тестовий ПК 0',
        ...over,
    });
}

function update(over: Partial<AgentUpdate> = {}): AgentUpdate {
    return AgentUpdateSchema.parse({
        state: 'waits',
        version: '1.3',
        target: '1.4',
        at: null,
        reason: null,
        canary: null,
        halted_by: null,
        held: false,
        can_update: false,
        ...over,
    });
}

function wrap(node: ReactNode) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
    return {
        invalidate,
        ...render(<QueryClientProvider client={queryClient}>{node}</QueryClientProvider>),
    };
}

function line(u: AgentUpdate, r: AgentRelease = release()) {
    return wrap(<AgentUpdateLine pc={{ agent_id: 7, agent_update: u }} release={r} />);
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(devicesApi.updateAgent).mockResolvedValue({ status: 'success' });
    vi.mocked(devicesApi.setUpdateHold).mockResolvedValue({ status: 'success' });
    vi.mocked(devicesApi.setAgentUpdates).mockResolvedValue({ status: 'success' });
});

describe('every state reads its sentence', () => {
    it.each([
        [
            'newest',
            update({ state: 'newest', version: '1.4' }),
            release(),
            'Агент 1.4 — найновіший',
        ],
        [
            'waits, switch on',
            update({ can_update: true }),
            release(),
            'Агент 1.3. Версія 1.4 встане сама, коли стіл буде вільний',
        ],
        [
            'waits, switch off',
            update({ can_update: true }),
            release({ auto: false }),
            'Агент 1.3. Є версія 1.4',
        ],
        [
            'the canary first',
            update({ state: 'canary', canary: 'Тестовий ПК 0', can_update: true }),
            release(),
            'Агент 1.3. Версію 1.4 спершу перевіряє ПК «Тестовий ПК 0»',
        ],
        ['in flight', update({ state: 'in_flight' }), release(), 'Агент оновлюється до 1.4…'],
        [
            'done',
            update({ state: 'done', version: '1.4', at: AT }),
            release(),
            'Агент оновлено до 1.4 28.11 о 14:05',
        ],
        [
            'failed',
            update({ state: 'failed', at: AT, reason: 'crash' }),
            release(),
            'Версія 1.4 не запустилась 28.11 о 14:05: впала під час запуску. ПК працює на 1.3.',
        ],
        [
            'deferred by the network',
            update({ state: 'deferred', at: AT, reason: 'network' }),
            release(),
            "Оновлення до 1.4 відкладено 28.11 о 14:05: не було зв'язку із сервером. Наступна спроба — сама.",
        ],
        [
            'halted elsewhere',
            update({ state: 'halted', halted_by: 'Тестовий ПК 2' }),
            release(),
            'Версію 1.4 зупинено: вона не запустилась на ПК «Тестовий ПК 2». Чекаємо наступну версію.',
        ],
        [
            'held',
            update({ state: 'held', held: true }),
            release(),
            'Агент 1.3. Оновлення для цього ПК вимкнено.',
        ],
        [
            'an agent below 1.3',
            update({ state: 'old_agent', version: '1.2' }),
            release(),
            'Агент 1.2 сам не оновлюється. Його ставлять один раз вручну: bootstrap.sh на цьому ПК.',
        ],
        [
            'the installer',
            update({ state: 'installer' }),
            release(),
            'Версія 1.4 потребує ручного встановлення: bootstrap.sh на цьому ПК.',
        ],
    ] as const)('%s', (_, u, r, text) => {
        line(u, r);
        expect(screen.getByText(text)).toBeInTheDocument();
    });

    it('a build with no signature says nothing on the card', () => {
        const { container } = line(update({ state: 'unsigned' }), release({ signed: false }));
        expect(container).toBeEmptyDOMElement();
    });
});

describe('the button', () => {
    it.each([
        'newest',
        'in_flight',
        'done',
        'failed',
        'halted',
        'held',
        'old_agent',
        'installer',
    ] as const)('is absent when the PC is %s', (state) => {
        line(update({ state, version: state === 'newest' ? '1.4' : '1.3', at: AT }));
        expect(screen.queryByRole('button', { name: NOW })).not.toBeInTheDocument();
    });

    it('is absent on a PC that waits but is not online', () => {
        line(update({ can_update: false }));
        expect(screen.queryByRole('button', { name: NOW })).not.toBeInTheDocument();
    });

    it('a press asks the page again and shows no toast', async () => {
        const user = userEvent.setup();
        const { invalidate } = line(update({ can_update: true }));
        await user.click(screen.getByRole('button', { name: NOW }));
        expect(devicesApi.updateAgent).toHaveBeenCalledWith(7);
        expect(invalidate).toHaveBeenCalled();
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('a refusal says the server sentence and the line stays as it was', async () => {
        const refusal =
            'За столом «Пайка 3» сканували 3 хв тому. Агент оновлюють, коли стіл не працює 10 хвилин.';
        vi.mocked(devicesApi.updateAgent).mockRejectedValue(new ApiError(409, { detail: refusal }));
        const user = userEvent.setup();
        const { invalidate } = line(update({ can_update: true }));

        await user.click(screen.getByRole('button', { name: NOW }));

        expect(await screen.findByRole('alert')).toHaveTextContent(refusal);
        expect(
            screen.getByText('Агент 1.3. Версія 1.4 встане сама, коли стіл буде вільний'),
        ).toBeInTheDocument();
        expect(screen.getByRole('button', { name: NOW })).toBeEnabled();
        expect(invalidate).not.toHaveBeenCalled();
    });
});

describe('the hold', () => {
    it('sends what the switch says', async () => {
        const user = userEvent.setup();
        line(update({ can_update: true }));
        await user.click(screen.getByRole('switch', { name: HOLD }));
        expect(devicesApi.setUpdateHold).toHaveBeenCalledWith(7, true);
    });

    it('a held PC shows the switch on, to turn it back', async () => {
        const user = userEvent.setup();
        line(update({ state: 'held', held: true }));
        const hold = screen.getByRole('switch', { name: HOLD });
        expect(hold).toBeChecked();
        await user.click(hold);
        expect(devicesApi.setUpdateHold).toHaveBeenCalledWith(7, false);
    });

    it('is not offered on a PC that cannot update itself', () => {
        line(update({ state: 'old_agent', version: '1.2' }));
        expect(screen.queryByRole('switch', { name: HOLD })).not.toBeInTheDocument();
    });
});

describe('the strip above the PCs', () => {
    const pcs = [
        { agent_id: 1, name: 'Тестовий ПК 0', agent_update: update({ can_update: true }) },
        { agent_id: 2, name: 'Тестовий ПК 1', agent_update: update({ state: 'canary' }) },
        { agent_id: 3, name: 'Старий ПК', agent_update: update({ state: 'old_agent' }) },
    ];

    it('says once that a build with no signature offers nothing, and draws no switch', () => {
        wrap(<AgentUpdatesStrip release={release({ signed: false })} pcs={pcs} />);
        expect(
            screen.getByText(
                'Оновлення агентів вимкнено: у цій збірці сайту немає підпису агента.',
            ),
        ).toBeInTheDocument();
        expect(screen.queryByRole('switch')).not.toBeInTheDocument();
    });

    it('the switch sends what it says and the canary is chosen among the PCs that update themselves', async () => {
        const user = userEvent.setup();
        wrap(<AgentUpdatesStrip release={release()} pcs={pcs} />);

        const toggle = screen.getByRole('switch', { name: SWITCH });
        expect(toggle).toBeChecked();
        await user.click(toggle);
        expect(devicesApi.setAgentUpdates).toHaveBeenCalledWith({ auto: false });

        const picker = screen.getByRole('combobox');
        expect(
            screen.getByRole('option', { name: 'ПК з найменшим номером — «Тестовий ПК 0»' }),
        ).toBeInTheDocument();
        expect(screen.queryByRole('option', { name: 'Старий ПК' })).not.toBeInTheDocument();
        await user.selectOptions(picker, '2');
        expect(devicesApi.setAgentUpdates).toHaveBeenLastCalledWith({ canary_id: 2 });
    });

    it('a refused switch says why and stays where the server has it', async () => {
        const refusal = 'Забагато запитів. Зачекайте хвилину і спробуйте ще раз.';
        vi.mocked(devicesApi.setAgentUpdates).mockRejectedValue(new ApiError(429, {}));
        const user = userEvent.setup();
        wrap(<AgentUpdatesStrip release={release()} pcs={pcs} />);
        await user.click(screen.getByRole('switch', { name: SWITCH }));
        expect(await screen.findByRole('alert')).toHaveTextContent(refusal);
        expect(screen.getByRole('switch', { name: SWITCH })).toBeChecked();
    });
});
