import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { directorApi, type MaterialPageInfo } from '@/api/director.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

import WarehouseTab from '../WarehouseTab';

vi.mock('@/api/director.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/director.api')>();
    return {
        ...actual,
        directorApi: {
            ...actual.directorApi,
            getWarehouses: vi.fn().mockResolvedValue([]),
            getWarehousePeople: vi.fn().mockResolvedValue([]),
            getWarehouseMoves: vi.fn(),
            getMaterialKinds: vi.fn().mockResolvedValue([]),
            getWarehouseSettings: vi.fn().mockResolvedValue({ auto_spend_by_scan: false }),
            getScanWriteOffs: vi.fn().mockResolvedValue([]),
            createMaterial: vi.fn(),
            fetchMaterialInfo: vi.fn(),
            photoFromUrl: vi.fn(),
        },
    };
});

// The create door has no media slots; the panel is only the edit door's.
vi.mock('@/features/catalog-media/MediaPanel', () => ({ MediaPanel: () => null }));

const LINK = 'https://shop.example/p/nickel';

const FOUND: MaterialPageInfo = {
    title: 'Нікелева стрічка 0,15×8 мм, 1 кг',
    description: 'Чистий нікель 99,6 %, ширина 8 мм, товщина 0,15 мм.',
    image_url: 'https://shop.example/media/nickel.jpg',
    image_preview: 'data:image/webp;base64,UklGRg==',
    image_note: '',
    source: 'shop.example',
};

function renderTab() {
    const loadData = vi.fn();
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <MemoryRouter>
            <QueryClientProvider client={queryClient}>
                <ToastProvider>
                    <ConfirmProvider>{children}</ConfirmProvider>
                </ToastProvider>
            </QueryClientProvider>
        </MemoryRouter>
    );
    render(
        <WarehouseTab
            materials={[]}
            specs={[]}
            loadData={loadData}
            permissions={['manage_warehouse', 'view_warehouse']}
        />,
        { wrapper },
    );
    return { loadData };
}

/** Opens «Новий матеріал» and reads `LINK` into it. */
async function fillFromSite(user: ReturnType<typeof userEvent.setup>) {
    await user.click(screen.getByRole('button', { name: 'Додати матеріал' }));
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText('Посилання на товар'), LINK);
    await user.click(within(dialog).getByRole('button', { name: 'Заповнити з сайту' }));
    return dialog;
}

describe('«Заповнити з сайту» on «Новий матеріал» («Ж-4d»)', () => {
    beforeEach(() => {
        vi.mocked(directorApi.fetchMaterialInfo).mockReset();
        vi.mocked(directorApi.createMaterial).mockReset();
        vi.mocked(directorApi.photoFromUrl).mockReset();
        vi.mocked(directorApi.createMaterial).mockResolvedValue({
            status: 'success',
            data: { id: 41 },
        });
        vi.mocked(directorApi.photoFromUrl).mockResolvedValue({
            status: 'success',
            data: { kind: 'photo', v: 'abc', thumb_v: 'abc', byte_size: 1024, report: {} },
        });
    });

    it('is disabled on an empty link and fetches nothing on a paste alone', async () => {
        const user = userEvent.setup();
        renderTab();
        await user.click(screen.getByRole('button', { name: 'Додати матеріал' }));
        const dialog = await screen.findByRole('dialog');

        const read = within(dialog).getByRole('button', { name: 'Заповнити з сайту' });
        expect(read).toBeDisabled();

        await user.type(within(dialog).getByLabelText('Посилання на товар'), LINK);
        expect(read).toBeEnabled();
        expect(directorApi.fetchMaterialInfo).not.toHaveBeenCalled();
    });

    it('says «Читаю сторінку…» while the page is read', async () => {
        const user = userEvent.setup();
        let answer: (info: MaterialPageInfo) => void = () => {};
        vi.mocked(directorApi.fetchMaterialInfo).mockReturnValue(
            new Promise((resolve) => {
                answer = resolve;
            }),
        );
        renderTab();

        const dialog = await fillFromSite(user);

        expect(
            await within(dialog).findByRole('button', { name: /Читаю сторінку…/ }),
        ).toBeDisabled();
        answer(FOUND);
        expect(
            await within(dialog).findByRole('button', { name: 'Заповнити з сайту' }),
        ).toBeEnabled();
    });

    it('fills the name, shows the description and the photo, and the name stays editable', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.fetchMaterialInfo).mockResolvedValue(FOUND);
        renderTab();

        const dialog = await fillFromSite(user);

        const name = within(dialog).getByLabelText('Назва (напр. Нікель 0.15)');
        await waitFor(() => expect(name).toHaveValue(FOUND.title));
        expect(directorApi.fetchMaterialInfo).toHaveBeenCalledWith(LINK);
        expect(within(dialog).getByText(FOUND.description)).toBeInTheDocument();
        expect(within(dialog).getByText(/опис у матеріалі не зберігається/)).toBeInTheDocument();
        expect(within(dialog).getByAltText('Фото товару зі сторінки shop.example')).toHaveAttribute(
            'src',
            FOUND.image_preview,
        );
        expect(within(dialog).getByLabelText('Зберегти фото з сайту')).toBeChecked();

        await user.clear(name);
        await user.type(name, 'Нікель 0,15×8');
        await user.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        await waitFor(() =>
            expect(directorApi.createMaterial).toHaveBeenCalledWith('Нікель 0,15×8', 'шт', 0, null),
        );
    });

    it('stores the photo after the material, on the new id, when the box is ticked', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.fetchMaterialInfo).mockResolvedValue(FOUND);
        const { loadData } = renderTab();

        const dialog = await fillFromSite(user);
        await within(dialog).findByLabelText('Зберегти фото з сайту');
        await user.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        await waitFor(() =>
            expect(directorApi.photoFromUrl).toHaveBeenCalledWith(41, FOUND.image_url),
        );
        const created = vi.mocked(directorApi.createMaterial).mock.invocationCallOrder[0] ?? 0;
        const photo = vi.mocked(directorApi.photoFromUrl).mock.invocationCallOrder[0] ?? 0;
        expect(created).toBeLessThan(photo);
        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
        expect(loadData).toHaveBeenCalled();
    });

    it('does not fetch the photo when the box is cleared', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.fetchMaterialInfo).mockResolvedValue(FOUND);
        renderTab();

        const dialog = await fillFromSite(user);
        await user.click(await within(dialog).findByLabelText('Зберегти фото з сайту'));
        expect(within(dialog).getByLabelText('Зберегти фото з сайту')).not.toBeChecked();
        await user.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(directorApi.createMaterial).toHaveBeenCalledTimes(1));
        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
        expect(directorApi.photoFromUrl).not.toHaveBeenCalled();
    });

    it('shows the server’s sentence under the button and leaves the name alone', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.fetchMaterialInfo).mockRejectedValue(
            new ApiError(422, { detail: 'Адресу не вдалося відкрити — перевірте посилання' }),
        );
        renderTab();

        const dialog = await fillFromSite(user);

        expect(await within(dialog).findByRole('alert')).toHaveTextContent(
            'Адресу не вдалося відкрити — перевірте посилання',
        );
        expect(within(dialog).getByLabelText('Назва (напр. Нікель 0.15)')).toHaveValue('');
        expect(within(dialog).queryByLabelText('Зберегти фото з сайту')).not.toBeInTheDocument();
    });

    it('says why there is no photo, and keeps nothing', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.fetchMaterialInfo).mockResolvedValue({
            ...FOUND,
            image_url: '',
            image_preview: '',
            image_note:
                'Фото з сайту не підійшло: за посиланням не зображення. Його можна додати вручну в картці матеріалу.',
        });
        renderTab();

        const dialog = await fillFromSite(user);

        expect(await within(dialog).findByText(/Фото з сайту не підійшло/)).toBeInTheDocument();
        expect(within(dialog).queryByLabelText('Зберегти фото з сайту')).not.toBeInTheDocument();
        await user.click(within(dialog).getByRole('button', { name: 'Зберегти' }));
        await waitFor(() => expect(directorApi.createMaterial).toHaveBeenCalledTimes(1));
        expect(directorApi.photoFromUrl).not.toHaveBeenCalled();
    });

    it('tells a refused photo on its own and does not undo the material', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.fetchMaterialInfo).mockResolvedValue(FOUND);
        vi.mocked(directorApi.photoFromUrl).mockRejectedValue(
            new ApiError(504, { detail: 'Сайт не відповів за 10 секунд' }),
        );
        renderTab();

        const dialog = await fillFromSite(user);
        await within(dialog).findByLabelText('Зберегти фото з сайту');
        await user.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        expect(
            await screen.findByText(
                `Матеріал «${FOUND.title}» створено, але фото з сайту не збереглося: сайт не відповів за 10 секунд. Додайте фото в картці матеріалу.`,
            ),
        ).toBeInTheDocument();
        expect(directorApi.createMaterial).toHaveBeenCalledTimes(1);
        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    });

    it('opens empty the next time', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.fetchMaterialInfo).mockResolvedValue(FOUND);
        renderTab();

        const dialog = await fillFromSite(user);
        await within(dialog).findByLabelText('Зберегти фото з сайту');
        await user.click(within(dialog).getByRole('button', { name: 'Скасувати' }));
        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

        await user.click(screen.getByRole('button', { name: 'Додати матеріал' }));
        const again = await screen.findByRole('dialog');
        expect(within(again).getByLabelText('Посилання на товар')).toHaveValue('');
        expect(within(again).getByLabelText('Назва (напр. Нікель 0.15)')).toHaveValue('');
        expect(within(again).queryByText(FOUND.description)).not.toBeInTheDocument();
    });

    it('drops a read that answers after its form was closed', async () => {
        const user = userEvent.setup();
        let answer: (info: MaterialPageInfo) => void = () => {};
        vi.mocked(directorApi.fetchMaterialInfo).mockReturnValue(
            new Promise((resolve) => {
                answer = resolve;
            }),
        );
        renderTab();

        const dialog = await fillFromSite(user);
        await within(dialog).findByRole('button', { name: /Читаю сторінку…/ });
        await user.click(within(dialog).getByRole('button', { name: 'Скасувати' }));
        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

        await user.click(screen.getByRole('button', { name: 'Додати матеріал' }));
        const next = await screen.findByRole('dialog');
        const name = within(next).getByLabelText('Назва (напр. Нікель 0.15)');
        await user.type(name, 'Термоусадка 12 мм');
        answer(FOUND);

        // Nothing of the old link reaches the new form, and nothing of it is kept.
        await new Promise((resolve) => setTimeout(resolve, 50));
        expect(name).toHaveValue('Термоусадка 12 мм');
        expect(within(next).queryByLabelText('Зберегти фото з сайту')).not.toBeInTheDocument();
        expect(within(next).queryByText(FOUND.description)).not.toBeInTheDocument();
        await user.click(within(next).getByRole('button', { name: 'Зберегти' }));
        await waitFor(() =>
            expect(directorApi.createMaterial).toHaveBeenCalledWith(
                'Термоусадка 12 мм',
                'шт',
                0,
                null,
            ),
        );
        expect(directorApi.photoFromUrl).not.toHaveBeenCalled();
    });
});
