import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import DossierRights from './DossierRights';
import { adminApi, type WorkerRights } from '@/api/admin.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

vi.mock('@/api/admin.api', () => ({
    adminApi: {
        getWorkerRights: vi.fn(),
        setWorkerPermission: vi.fn(),
        applyPostRights: vi.fn(),
    },
}));

/** What GET /admin/worker/{id}/permissions answers about the person on screen. */
function rights(over: Partial<WorkerRights> = {}): WorkerRights {
    return {
        worker_id: 28,
        full_name: 'Шпак Жанна',
        role_label: 'Бригадир',
        long_session: true,
        base: ['submit_reports'],
        granted: [],
        revoked: [],
        effective: ['submit_reports'],
        locked: [],
        editable: true,
        refusal: null,
        all_permissions: [
            { code: 'submit_reports', label: 'Здає зміни' },
            { code: 'access_control_panel', label: 'Відкриває панель керування' },
            { code: 'view_all_logs', label: 'Бачить явку і виробіток усіх' },
            { code: 'view_warehouse', label: 'Бачить склад' },
        ],
        viewer_permissions: [
            'submit_reports',
            'access_control_panel',
            'view_all_logs',
            'view_warehouse',
        ],
        ...over,
    };
}

function renderRights(over: Partial<WorkerRights> = {}, wearsPostBundle = false) {
    vi.mocked(adminApi.getWorkerRights).mockResolvedValue(rights(over));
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
        <DossierRights
            workerId={28}
            isSelf={false}
            wearsPostBundle={wearsPostBundle}
            onChangePassword={vi.fn()}
            canResetPassword={false}
            onResetPassword={vi.fn()}
            isResettingPassword={false}
            canReopenFirstPassword={false}
            onReopenFirstPassword={vi.fn()}
            isReopeningFirstPassword={false}
        />,
        { wrapper },
    );
}

beforeEach(() => {
    vi.clearAllMocks();
});

/**
 * «Л-2d», fix 3: a post's own bundle is labelled after the post, so «Старший»
 * the post and «Старший» the named bundle print the same word under the same
 * sentence while granting different things. The badge says which kind this is,
 * and the line under it says where to go and change it.
 */
describe('DossierRights base line', () => {
    it('calls a post’s own bundle a post, and points at «Довідник посад»', async () => {
        renderRights({ role_label: 'Груп лідер' }, true);

        expect(await screen.findByText('База:')).toBeInTheDocument();
        expect(screen.getByText('Груп лідер')).toBeInTheDocument();
        expect(screen.getByText('посада')).toBeInTheDocument();
        expect(screen.getByText(/змінюють їх у «Довіднику посад»/)).toBeInTheDocument();
    });

    it('calls a named bundle a bundle, and points at «Системні ролі»', async () => {
        renderRights({ role_label: 'Бригадир' }, false);

        expect(await screen.findByText('набір прав')).toBeInTheDocument();
        expect(screen.getByText(/змінюють його у «Системних ролях»/)).toBeInTheDocument();
    });
});

/**
 * «Л-2d», fix 5: `access_control_panel` opens the door and nothing behind it.
 * Every section in the panel carries a right of its own, so the row has to say
 * what this particular person would find once the door is open — the owner's
 * «switch that does nothing» is a switch that opens an empty room.
 */
describe('DossierRights and the panel right', () => {
    it('names the sections this person’s other rights already open', async () => {
        renderRights({
            base: ['submit_reports', 'view_all_logs'],
            effective: ['submit_reports', 'view_all_logs'],
        });

        expect(await screen.findByText(/Відкриє розділи:/)).toBeInTheDocument();
        // «Огляд», «Якість», «Батареї» and «Люди» all sit behind view_all_logs.
        expect(screen.getByText(/Огляд, Якість, Батареї, Люди/)).toBeInTheDocument();
    });

    it('names only the sections the person’s bundle was narrowed to', async () => {
        renderRights({
            base: ['submit_reports', 'view_all_logs', 'manage_printers'],
            effective: ['submit_reports', 'view_all_logs', 'manage_printers'],
            // «Р-16»: the panel draws the overlap of the rights and the list,
            // so the row names the overlap — «Якість» is behind a right the
            // person holds and still is not drawn.
            panel_sections: ['main', 'printers', 'audit'],
        });

        expect(await screen.findByText('Відкриє розділи: Огляд, Принтери.')).toBeInTheDocument();
    });

    it('says plainly that the panel would open empty, and what to add first', async () => {
        renderRights();

        expect(await screen.findByText(/Жодного розділу/)).toBeInTheDocument();
        expect(screen.getByText(/«Бачить явку і виробіток усіх»/)).toBeInTheDocument();
    });
});

/**
 * «Л-2d», fix 6, second half: «змінено вручну» marks a deviation from the base
 * and nothing else. A right the base already carries, ticked by hand as well,
 * used to wear the badge — and sent readers looking for a decision nobody made.
 */
describe('DossierRights and the «змінено вручну» badge', () => {
    it('leaves a right the base already carries unmarked', async () => {
        renderRights({
            base: ['submit_reports'],
            granted: ['submit_reports'],
            effective: ['submit_reports'],
        });

        await screen.findByText('База:');
        expect(screen.queryByText('змінено вручну')).not.toBeInTheDocument();
    });

    it('marks a right the base does not carry', async () => {
        renderRights({
            base: ['submit_reports'],
            granted: ['access_control_panel'],
            effective: ['submit_reports', 'access_control_panel'],
        });

        expect(await screen.findByText('змінено вручну')).toBeInTheDocument();
    });
});
