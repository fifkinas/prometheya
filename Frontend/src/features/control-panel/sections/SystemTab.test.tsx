import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { staffApi } from '@/api/staff.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import SystemTab from './SystemTab';

// The cards themselves have their own tests; here they are stand-ins, so what
// is pinned is the tab: which cards it draws for whom, and that one card's
// crash stays inside that card. The tablet-password card is the real one: its
// tests moved here with it from «Принтери» («И-1»).
const hostLoad = vi.hoisted(() => ({ broken: false }));

vi.mock('@/features/control-panel/sections/system/HostLoadPanel', () => ({
    default: () => {
        if (hostLoad.broken)
            throw new TypeError("Cannot read properties of undefined (reading 'min')");
        return <p>картка навантаження</p>;
    },
}));
vi.mock('@/features/control-panel/sections/system/RetentionPanel', () => ({
    default: () => <p>картка зберігання</p>,
}));
vi.mock('@/features/control-panel/sections/system/MergeRulesPanel', () => ({
    default: () => <p>картка злиття</p>,
}));
vi.mock('@/features/control-panel/sections/system/WorkBreaksCard', () => ({
    default: () => <p>картка перерв</p>,
}));
vi.mock('@/features/control-panel/sections/system/PartNamesCard', () => ({
    default: () => <p>картка назв деталей</p>,
}));
vi.mock('@/features/control-panel/sections/system/BackupPanel', () => ({
    default: () => <p>картка копій</p>,
}));
vi.mock('@/features/control-panel/sections/system/HomeLoginSwitchCard', () => ({
    default: () => <p>картка входу з дому</p>,
}));
vi.mock('@/features/control-panel/sections/system/AssistantSettingsCard', () => ({
    default: () => <p>картка асистента</p>,
}));

vi.mock('@/api/staff.api', () => ({
    staffApi: {
        getKioskPassword: vi.fn(),
        changeKioskPassword: vi.fn(),
        resetKioskPassword: vi.fn(),
    },
}));

const DOOR_LINE = 'Вікна зберігання даних змінюють керівник зміни, директор і програміст';

function renderTab(
    viewerRole = 'super_admin',
    viewerRank: number | null = null,
    canManageAssistant = false,
) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(
        <SystemTab
            viewerRole={viewerRole}
            viewerRank={viewerRank}
            canManageAssistant={canManageAssistant}
        />,
        { wrapper },
    );
}

beforeEach(() => {
    vi.clearAllMocks();
    hostLoad.broken = false;
    vi.mocked(staffApi.getKioskPassword).mockResolvedValue({
        configured: true,
        updated_at: '2026-08-28T14:05:00+03:00',
    });
    vi.mocked(staffApi.changeKioskPassword).mockResolvedValue({ status: 'success' });
    vi.mocked(staffApi.resetKioskPassword).mockResolvedValue({ status: 'success' });
});

describe('SystemTab («Ш-5»: the retention card behind rank 5, every card in a boundary)', () => {
    it('below rank 5 the retention card is not drawn, and one line says who changes it', () => {
        renderTab('hr', 4);

        expect(screen.queryByText('картка зберігання')).not.toBeInTheDocument();
        expect(screen.getByText(DOOR_LINE)).toBeInTheDocument();
        expect(screen.getByText('картка навантаження')).toBeInTheDocument();
        expect(screen.getByText('картка злиття')).toBeInTheDocument();
        // «Р-27» pass 3: the access cards live in «Безпека» now (SecurityTab).
        expect(screen.queryByText('Hik-Connect')).not.toBeInTheDocument();
        expect(screen.getByText('картка перерв')).toBeInTheDocument();
    });

    it.each([
        ['shift_lead', 5],
        ['super_admin', 6],
        ['programmer', 6],
    ])('%s (rank %i) sees the card', (role, rank) => {
        renderTab(role, rank);

        expect(screen.getByText('картка зберігання')).toBeInTheDocument();
        expect(screen.queryByText(DOOR_LINE)).not.toBeInTheDocument();
    });

    // «ПМ-1a» S3: the card shows money and saves the shift lead's own limit,
    // so it is drawn for `manage_assistant` alone — absent, not disabled.
    it('the assistant card is absent for a shift lead without manage_assistant', () => {
        renderTab('shift_lead', 5, false);

        expect(screen.queryByText('картка асистента')).not.toBeInTheDocument();
        expect(screen.queryByText('Асистент')).not.toBeInTheDocument();
        expect(screen.getByText('картка навантаження')).toBeInTheDocument();
    });

    it('the director with manage_assistant sees the assistant card', () => {
        renderTab('super_admin', 6, true);

        expect(screen.getByText('картка асистента')).toBeInTheDocument();
    });

    it('a rank the server did not send falls back to the role', () => {
        renderTab('sub_admin', null);

        expect(screen.getByText(DOOR_LINE)).toBeInTheDocument();
    });

    it('a card that throws says so, and the others stay', () => {
        hostLoad.broken = true;
        // React reports a caught render error to the console; it is the point here.
        const quiet = vi.spyOn(console, 'error').mockImplementation(() => {});

        renderTab('super_admin', 6);

        expect(
            screen.getByText(
                'Картка «Навантаження сервера» не відкрилася - перезавантажте сторінку',
            ),
        ).toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: 'Перезавантажити сторінку' }),
        ).toBeInTheDocument();
        expect(screen.getByText('картка зберігання')).toBeInTheDocument();
        expect(screen.getByText('картка злиття')).toBeInTheDocument();
        expect(screen.getByText('картка перерв')).toBeInTheDocument();
        quiet.mockRestore();
    });
});

describe('the copies card («И-1»: the programmer alone)', () => {
    it('is drawn for the programmer', () => {
        renderTab('programmer', 6);

        expect(screen.getByText('картка копій')).toBeInTheDocument();
    });

    it.each([
        ['super_admin', 6],
        ['shift_lead', 5],
        ['hr', 4],
    ])('is not drawn for %s (rank %i), who would meet a 403', (role, rank) => {
        renderTab(role, rank);

        expect(screen.queryByText('картка копій')).not.toBeInTheDocument();
    });

    it('stands after the server load and before the retention windows; the password is last, after the part names', async () => {
        renderTab('programmer', 6);
        await screen.findByRole('heading', { name: 'Пароль планшетів' });

        const order = [
            'картка навантаження',
            'картка копій',
            'картка зберігання',
            'картка злиття',
            'картка перерв',
            'картка назв деталей',
            'Пароль планшетів',
        ].map((text) => screen.getByText(text));
        order.slice(1).forEach((card, i) => {
            const before = order[i]!;
            expect(before.compareDocumentPosition(card) & Node.DOCUMENT_POSITION_FOLLOWING).toBe(
                Node.DOCUMENT_POSITION_FOLLOWING,
            );
        });
    });
});

describe('the tablets password', () => {
    it('says the kiosk is open until a password is set', async () => {
        vi.mocked(staffApi.getKioskPassword).mockResolvedValue({
            configured: false,
            updated_at: null,
        });
        renderTab();

        expect(await screen.findByText(/Пароль не встановлено/)).toBeInTheDocument();
        // There is no current password to prove, and a field for one would be
        // a question with no answer.
        expect(screen.queryByLabelText('Поточний пароль')).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Встановити пароль' })).toBeInTheDocument();
    });

    it('sends the current and the new password, and empties the form only on success', async () => {
        renderTab();
        const user = userEvent.setup();

        const current = await screen.findByLabelText('Поточний пароль');
        await user.type(current, 'Стара-2026');
        await user.type(screen.getByLabelText('Новий пароль'), 'Нова-2026');
        await user.click(screen.getByRole('button', { name: 'Змінити пароль' }));

        await waitFor(() => {
            expect(staffApi.changeKioskPassword).toHaveBeenCalledWith('Стара-2026', 'Нова-2026');
        });
        // Invariant 29: emptied because the server said yes.
        await waitFor(() => {
            expect(screen.getByLabelText('Поточний пароль')).toHaveValue('');
            expect(screen.getByLabelText('Новий пароль')).toHaveValue('');
        });
    });

    it('a refused change stays on screen in the server’s words', async () => {
        vi.mocked(staffApi.changeKioskPassword).mockRejectedValue(
            new Error('Поточний пароль планшетів невірний'),
        );
        renderTab();
        const user = userEvent.setup();

        await user.type(await screen.findByLabelText('Поточний пароль'), 'не той');
        await user.type(screen.getByLabelText('Новий пароль'), 'Нова-2026');
        await user.click(screen.getByRole('button', { name: 'Змінити пароль' }));

        expect(await screen.findByText('Поточний пароль планшетів невірний')).toBeInTheDocument();
        // The typed passwords survive the refusal — nothing pretended to save.
        expect(screen.getByLabelText('Поточний пароль')).toHaveValue('не той');
        expect(screen.getByLabelText('Новий пароль')).toHaveValue('Нова-2026');
    });

    it('offers the emergency reset to rank six only, behind a question', async () => {
        renderTab('hr');
        await screen.findByLabelText('Поточний пароль');
        expect(
            screen.queryByRole('button', { name: 'Не знаю поточного пароля' }),
        ).not.toBeInTheDocument();
    });

    it('the emergency reset asks first and sets the new password in the same motion', async () => {
        renderTab('super_admin');
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Не знаю поточного пароля' }));
        // The reset flow replaces the change flow: no field for a password
        // nobody knows.
        expect(screen.queryByLabelText('Поточний пароль')).not.toBeInTheDocument();
        await user.type(screen.getByLabelText('Новий пароль'), 'Нова-2026');
        await user.click(screen.getByRole('button', { name: 'Скинути і встановити новий' }));

        const dialog = await screen.findByRole('dialog', { name: /Скинути пароль планшетів/ });
        expect(staffApi.resetKioskPassword).not.toHaveBeenCalled();
        await user.click(within(dialog).getByRole('button', { name: 'Скинути' }));

        await waitFor(() => {
            expect(staffApi.resetKioskPassword).toHaveBeenCalledWith('Нова-2026');
        });
    });
});
