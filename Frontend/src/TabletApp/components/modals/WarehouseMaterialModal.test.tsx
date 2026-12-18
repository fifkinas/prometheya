import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { directorApi } from '@/api/director.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import WarehouseMaterialModal from './WarehouseMaterialModal';

vi.mock('@/api/director.api', () => ({
    directorApi: { getMaterialKinds: vi.fn() },
}));

/**
 * The material form, and the one field it refuses to draw.
 *
 * `PUT /warehouse/materials/{id}` tells «leave the kind alone» from «clear it»
 * by whether the key is in the payload at all, so a screen that shows the
 * dropdown without sending the field on every save would let somebody pick
 * «Конектор», press «Зберегти», be told it saved, and find the material with
 * no kind on the next screen. The dropdown therefore appears only for a caller
 * that passes the value in and takes it back out.
 */
const A_MATERIAL = {
    id: 4,
    name: 'Нікель 0.15',
    current_stock: 120,
    unit: 'кг',
    kind: 'weld_strip',
    media: { photo: null, model3d: null, model3d_thumb: null },
};

const KINDS = [
    { id: 1, code: 'connector', label_uk: 'Конектор', display_order: 1, is_active: true },
    { id: 2, code: 'balancer', label_uk: 'Балансир', display_order: 2, is_active: true },
    { id: 3, code: 'wire', label_uk: 'Провід', display_order: 3, is_active: false },
];

function renderModal(props: Partial<Parameters<typeof WarehouseMaterialModal>[0]> = {}) {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    // The two providers `main.tsx` mounts above the whole application: the
    // media panel toasts a refusal and asks before it deletes, and both are
    // context, not props.
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(
        <WarehouseMaterialModal
            isOpen
            isCreate={false}
            editName="Нікель 0.15"
            setEditName={vi.fn()}
            editUnit="кг"
            setEditUnit={vi.fn()}
            isSubmitting={false}
            onClose={vi.fn()}
            onSubmit={vi.fn()}
            {...props}
        />,
        { wrapper },
    );
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(directorApi.getMaterialKinds).mockResolvedValue(KINDS);
});

describe('WarehouseMaterialModal', () => {
    it('draws no kind field, and asks for no dictionary, without the two props', () => {
        renderModal();

        expect(screen.queryByRole('combobox', { name: 'Вид' })).not.toBeInTheDocument();
        expect(directorApi.getMaterialKinds).not.toHaveBeenCalled();
    });

    it('offers the active kinds and «Без виду»', async () => {
        renderModal({ editKind: null, setEditKind: vi.fn() });

        const select = await screen.findByRole('combobox', { name: 'Вид' });
        await waitFor(() => expect(select).toBeEnabled());

        expect(screen.getByRole('option', { name: 'Без виду' })).toBeInTheDocument();
        expect(screen.getByRole('option', { name: 'Конектор' })).toBeInTheDocument();
        // Retired in the dictionary and named by nothing here.
        expect(screen.queryByRole('option', { name: 'Провід' })).not.toBeInTheDocument();
    });

    it('reports the code it was given, and null for «Без виду»', async () => {
        const setEditKind = vi.fn();
        renderModal({ editKind: null, setEditKind });

        const select = await screen.findByRole('combobox', { name: 'Вид' });
        await waitFor(() => expect(select).toBeEnabled());

        await userEvent.selectOptions(select, 'balancer');
        expect(setEditKind).toHaveBeenCalledWith('balancer');

        setEditKind.mockClear();
        await userEvent.selectOptions(select, '');
        expect(setEditKind).toHaveBeenCalledWith(null);
    });

    it('keeps a kind the material already names after it was retired', async () => {
        renderModal({ editKind: 'wire', setEditKind: vi.fn() });

        const select = await screen.findByRole('combobox', { name: 'Вид' });
        await waitFor(() => expect(select).toHaveValue('wire'));
    });

    it('names why the kinds are missing, and that saving still works', async () => {
        vi.mocked(directorApi.getMaterialKinds).mockRejectedValue(new Error('Немає зв’язку'));
        renderModal({ editKind: null, setEditKind: vi.fn() });

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Види комплектуючих не завантажилися: Немає зв’язку. Оновіть сторінку - матеріал зберігається і без виду.',
        );
    });

    it('offers the photograph and the model of a material being edited', () => {
        renderModal({ material: A_MATERIAL, onMediaChanged: vi.fn(), canManageMedia: true });

        expect(screen.getByRole('button', { name: 'Завантажити фото' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Завантажити модель' })).toBeInTheDocument();
    });

    it('offers neither to a material that does not exist yet', () => {
        // A card being created has no id, and an upload needs somewhere to go.
        // A picker that quietly does nothing is worse than no picker.
        renderModal({ isCreate: true, material: null, onMediaChanged: vi.fn() });

        expect(screen.queryByRole('button', { name: /Завантажити/ })).toBeNull();
    });

    it('offers neither on a door that hangs no files, like the battery card', () => {
        renderModal({ editKind: null, setEditKind: vi.fn() });

        expect(screen.queryByRole('button', { name: /Завантажити/ })).toBeNull();
    });
});
