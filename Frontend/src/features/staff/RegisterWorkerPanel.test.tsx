import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { ApiError } from '@/api/client';
import RegisterWorkerPanel from './RegisterWorkerPanel';
import { adminApi } from '@/api/admin.api';
import { staffApi, type CreatedWorker } from '@/api/staff.api';

vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return {
        ...actual,
        staffApi: {
            getSpecializations: vi.fn(),
            createWorker: vi.fn(),
        },
    };
});

vi.mock('@/api/admin.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/admin.api')>();
    return {
        ...actual,
        adminApi: { uploadWorkerPhoto: vi.fn() },
    };
});

const NAME_FIELD = 'Прізвище та ім’я';
const SUBMIT = 'Додати до штату';

const created: CreatedWorker = {
    id: 77,
    unique_code: '048',
    full_name: 'Петренко Іван',
    specialization: 'solderer',
};

/** The 409 the server answers with, tag and all. */
const namesake = () =>
    new ApiError(409, {
        detail: '«Петренко Іван» вже є в системі — табельний номер 014',
        code: 'duplicate_name',
    });

function renderPanel() {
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
    return render(<RegisterWorkerPanel />, { wrapper });
}

async function typeName(user: ReturnType<typeof userEvent.setup>, name: string) {
    await user.type(await screen.findByLabelText(NAME_FIELD), name);
    await user.click(screen.getByRole('button', { name: SUBMIT }));
}

describe('RegisterWorkerPanel and the namesake', () => {
    beforeEach(() => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue([
            { value: 'solderer', label: 'Паяльщик', default_role_label: 'Працівник' },
            { value: 'shift_lead', label: 'Керівник зміни', default_role_label: 'Керівник зміни' },
        ]);
        vi.mocked(staffApi.createWorker).mockReset();
    });

    it('asks whether the namesake is a different person, and resends with the flag', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.createWorker)
            .mockRejectedValueOnce(namesake())
            .mockResolvedValueOnce(created);
        renderPanel();

        await typeName(user, 'Петренко Іван');

        // The question names who is already there and their payroll number —
        // that is the half of the message the foreman acts on.
        expect(await screen.findByText(/табельний номер 014/)).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Так, це інша людина' }));

        await waitFor(() => expect(staffApi.createWorker).toHaveBeenCalledTimes(2));
        const resent = vi.mocked(staffApi.createWorker).mock.calls[1]?.[0];
        expect(resent).toMatchObject({
            full_name: 'Петренко Іван',
            allow_duplicate_name: true,
        });
        expect(await screen.findByText(/табельний № 048/)).toBeInTheDocument();
    });

    it('sends no flag on the first attempt — the question is always asked once', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.createWorker).mockResolvedValueOnce(created);
        renderPanel();

        await typeName(user, 'Петренко Іван');

        await waitFor(() => expect(staffApi.createWorker).toHaveBeenCalledTimes(1));
        const sent = vi.mocked(staffApi.createWorker).mock.calls[0]?.[0];
        expect(sent?.allow_duplicate_name).toBe(undefined);
    });

    it('creates nobody when the answer is «це той самий», and keeps the number on screen', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.createWorker).mockRejectedValueOnce(namesake());
        renderPanel();

        await typeName(user, 'Петренко Іван');
        await user.click(await screen.findByRole('button', { name: 'Скасувати' }));

        await waitFor(() => expect(staffApi.createWorker).toHaveBeenCalledTimes(1));
        // The message stays under the field rather than vanishing with the
        // dialog: it carries the number of the person who is already there.
        expect(await screen.findByText(/табельний номер 014/)).toBeInTheDocument();
    });

    it('does not turn any other refusal into the namesake question', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.createWorker).mockRejectedValueOnce(
            new ApiError(409, { detail: 'Цей номер телефону вже використовує: Петренко Іван' }),
        );
        renderPanel();

        await typeName(user, 'Петренко Іван');

        // Both the toast and the field carry it, so this counts rather than
        // demanding exactly one.
        expect(
            (await screen.findAllByText(/Цей номер телефону вже використовує/)).length,
        ).toBeGreaterThan(0);
        expect(
            screen.queryByRole('button', { name: 'Так, це інша людина' }),
        ).not.toBeInTheDocument();
        expect(staffApi.createWorker).toHaveBeenCalledTimes(1);
    });
});

describe('RegisterWorkerPanel says what the form is about to do', () => {
    beforeEach(() => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue([
            { value: 'solderer', label: 'Паяльщик', default_role_label: 'Працівник' },
            { value: 'shift_lead', label: 'Керівник зміни', default_role_label: 'Керівник зміни' },
        ]);
        vi.mocked(staffApi.createWorker).mockReset();
    });

    it('names the rights the chosen post hands out', async () => {
        const user = userEvent.setup();
        renderPanel();

        const posts = await screen.findByLabelText(/Посада/);
        // Awaited: the dictionary arrives from a query, and the <select> is on
        // screen with nothing but the placeholder in it until it does.
        await screen.findByRole('option', { name: 'Керівник зміни' });
        await user.selectOptions(posts, 'shift_lead');

        expect(
            await screen.findByText('Ця посада дає права: «Керівник зміни»'),
        ).toBeInTheDocument();
    });

    it('refuses a one-word name before the round trip, in the server’s words', async () => {
        const user = userEvent.setup();
        renderPanel();

        await typeName(user, 'Іван');

        expect(await screen.findByText('Вкажіть прізвище та ім’я працівника')).toBeInTheDocument();
        expect(staffApi.createWorker).not.toHaveBeenCalled();
    });
});

/**
 * The photograph is a second request, and that is the whole design.
 *
 * Embedding it in the create payload looked simpler until the namesake
 * question: a 409 makes this form resend everything it sent, which would push
 * a multi-megabyte file over factory Wi-Fi a second time. So the file waits
 * for an id.
 */
describe('RegisterWorkerPanel and the photograph', () => {
    beforeEach(() => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue([
            { value: 'solderer', label: 'Паяльщик', default_role_label: 'Працівник' },
        ]);
        vi.mocked(staffApi.createWorker).mockReset();
        vi.mocked(adminApi.uploadWorkerPhoto).mockReset();
        // jsdom implements neither, and the preview is an object URL.
        URL.createObjectURL = vi.fn(() => 'blob:face');
        URL.revokeObjectURL = vi.fn();
    });

    const aPhotograph = () => new File([new Uint8Array(8)], 'face.png', { type: 'image/png' });

    async function choosePhoto(user: ReturnType<typeof userEvent.setup>) {
        await user.upload(await screen.findByLabelText('Фото працівника'), aPhotograph());
    }

    it('sends the photograph only once the person has an id', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.createWorker).mockResolvedValueOnce(created);
        vi.mocked(adminApi.uploadWorkerPhoto).mockResolvedValueOnce({
            version: 1,
            bg_removed: true,
        });
        renderPanel();

        await choosePhoto(user);
        await typeName(user, 'Петренко Іван');

        await waitFor(() => expect(adminApi.uploadWorkerPhoto).toHaveBeenCalledTimes(1));
        // 77 is the id the server just assigned — there was nothing to address
        // the upload to before it answered.
        expect(vi.mocked(adminApi.uploadWorkerPhoto).mock.calls[0]?.[0]).toBe(77);
    });

    it('sends nothing when the person was not created', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.createWorker).mockRejectedValueOnce(namesake());
        renderPanel();

        await choosePhoto(user);
        await typeName(user, 'Петренко Іван');

        // The namesake question is still open, and a photograph uploaded now
        // would land on nobody.
        expect(await screen.findByText(/табельний номер 014/)).toBeInTheDocument();
        expect(adminApi.uploadWorkerPhoto).not.toHaveBeenCalled();
    });

    it('says the worker was added even when the photograph was not', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.createWorker).mockResolvedValueOnce(created);
        vi.mocked(adminApi.uploadWorkerPhoto).mockRejectedValueOnce(
            new Error('Файл завеликий — оберіть фото до 10 МБ'),
        );
        renderPanel();

        await choosePhoto(user);
        await typeName(user, 'Петренко Іван');

        // Invariant 29 the other way round: the create really did go through,
        // and reporting it as a failure would have HR enter the person twice.
        expect(await screen.findByText(/Працівника додано, але фото не завантажено/)).toBeVisible();
        expect(await screen.findByText(/табельний № 048/)).toBeInTheDocument();
    });

    it('says so quietly when the background could not be removed', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.createWorker).mockResolvedValueOnce(created);
        vi.mocked(adminApi.uploadWorkerPhoto).mockResolvedValueOnce({
            version: 1,
            bg_removed: false,
        });
        renderPanel();

        await choosePhoto(user);
        await typeName(user, 'Петренко Іван');

        // The owner, 25.08.2026: the background is decoration, not a gate.
        expect(await screen.findByText(/фон прибрати не вдалося/)).toBeVisible();
    });

    it('does not upload anything when no photograph was chosen', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.createWorker).mockResolvedValueOnce(created);
        renderPanel();

        await typeName(user, 'Петренко Іван');

        await waitFor(() => expect(staffApi.createWorker).toHaveBeenCalledTimes(1));
        expect(adminApi.uploadWorkerPhoto).not.toHaveBeenCalled();
    });
});
