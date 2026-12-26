import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { ApiError } from '@/api/client';
import { todayLocalISO } from '@/lib/date';
import { enterDay, lendShowPicker, typedDay } from '@/test/dateField';
import RegisterWorkerPanel from './RegisterWorkerPanel';
import { adminApi } from '@/api/admin.api';
import {
    staffApi,
    type CreatedWorker,
    type SimilarPeople,
    type SimilarPerson,
} from '@/api/staff.api';

vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return {
        ...actual,
        staffApi: {
            getSpecializations: vi.fn(),
            createWorker: vi.fn(),
            // «ДЛ-1a»: nothing similar unless a test says otherwise.
            findSimilar: vi.fn().mockResolvedValue({ any: false, detail: null, matches: [] }),
        },
    };
});

vi.mock('@/api/admin.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/admin.api')>();
    return {
        ...actual,
        adminApi: {
            uploadWorkerPhoto: vi.fn(),
            recropWorkerPhoto: vi.fn(),
            restoreWorker: vi.fn(),
        },
    };
});

const NAME_FIELD = 'Прізвище, ім’я, по батькові';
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
        detail: '«Петренко Іван» вже є в системі - табельний номер 014',
        code: 'duplicate_name',
    });

function renderPanel(
    canSetEmployment = false,
    extra: {
        canRestore?: boolean;
        onOpenPerson?: (workerId: number) => void;
        earliestKindSince?: string | null;
    } = {},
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
    return render(<RegisterWorkerPanel canSetEmployment={canSetEmployment} {...extra} />, {
        wrapper,
    });
}

async function typeName(user: ReturnType<typeof userEvent.setup>, name: string) {
    await user.type(await screen.findByLabelText(NAME_FIELD), name);
    await user.click(screen.getByRole('button', { name: SUBMIT }));
}

/** One card the server names under the name field («ДЛ-1a»). */
const similarCard = (over: Partial<SimilarPerson> = {}): SimilarPerson => ({
    id: 14,
    full_name: 'Петренко Іван Олегович',
    unique_code: '014',
    post_label: 'Паяльщик',
    archived: false,
    archive_reason: null,
    kind: 'likely',
    registered_by: 'Кадровик Ольга',
    registered_at: '2026-11-18T10:02:00+02:00',
    ...over,
});

const NOTHING_SIMILAR: SimilarPeople = { any: false, detail: null, matches: [] };

describe('RegisterWorkerPanel and the similar people («ДЛ-1a»)', () => {
    beforeEach(() => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: [
                { value: 'solderer', label: 'Паяльщик' },
                { value: 'shift_lead', label: 'Керівник зміни' },
            ],
        });
        vi.mocked(staffApi.createWorker).mockReset();
        vi.mocked(staffApi.findSimilar).mockReset();
        vi.mocked(staffApi.findSimilar).mockResolvedValue(NOTHING_SIMILAR);
        vi.mocked(adminApi.restoreWorker).mockReset();
    });
    // The other blocks below never set the read, so a test here must not
    // leave a list of matches standing for them.
    afterEach(() => {
        vi.mocked(staffApi.findSimilar).mockResolvedValue(NOTHING_SIMILAR);
    });

    it('names the similar people under the field before the button is pressed', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.findSimilar).mockResolvedValue({
            any: true,
            detail: 'Схожа людина вже є в системі',
            matches: [similarCard()],
        });
        renderPanel();

        await user.type(await screen.findByLabelText(NAME_FIELD), 'Петренко Іван');

        expect(await screen.findByText('Схожі люди вже є в системі')).toBeInTheDocument();
        expect(screen.getByText('Петренко Іван Олегович')).toBeInTheDocument();
        expect(
            screen.getByText(/№ 014 · Паяльщик · Додав\(ла\) Кадровик Ольга 18\.11\.2026/),
        ).toBeInTheDocument();
        expect(staffApi.findSimilar).toHaveBeenLastCalledWith('Петренко Іван', null);
        expect(staffApi.createWorker).not.toHaveBeenCalled();
    });

    it('asks only once the name has two words', async () => {
        const user = userEvent.setup();
        renderPanel();
        const field = await screen.findByLabelText(NAME_FIELD);

        await user.type(field, 'Петренко');
        await act(async () => {
            await new Promise((resolve) => setTimeout(resolve, 500));
        });
        expect(staffApi.findSimilar).not.toHaveBeenCalled();

        await user.type(field, ' Іван');
        await waitFor(() =>
            expect(staffApi.findSimilar).toHaveBeenCalledWith('Петренко Іван', null),
        );
    });

    it('refuses to send past the warning until «Це інша людина» is ticked, then sends the flag', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.findSimilar).mockResolvedValue({
            any: true,
            detail: null,
            matches: [similarCard({ kind: 'same', full_name: 'Петренко Іван' })],
        });
        vi.mocked(staffApi.createWorker).mockResolvedValueOnce(created);
        renderPanel();

        await user.type(await screen.findByLabelText(NAME_FIELD), 'Петренко Іван');
        await screen.findByText('Схожі люди вже є в системі');
        await user.click(screen.getByRole('button', { name: SUBMIT }));

        expect(await screen.findByText(/Перевірте схожі картки вище/)).toBeInTheDocument();
        expect(staffApi.createWorker).not.toHaveBeenCalled();

        await user.click(screen.getByRole('checkbox', { name: /Це інша людина/ }));
        await user.click(screen.getByRole('button', { name: SUBMIT }));

        await waitFor(() => expect(staffApi.createWorker).toHaveBeenCalledTimes(1));
        expect(vi.mocked(staffApi.createWorker).mock.calls[0]?.[0]).toMatchObject({
            full_name: 'Петренко Іван',
            allow_duplicate_name: true,
        });
        expect(await screen.findByText(/табельний № 048/)).toBeInTheDocument();
    });

    it('sends no flag when nothing similar stands', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.createWorker).mockResolvedValueOnce(created);
        renderPanel();

        await typeName(user, 'Петренко Іван');

        await waitFor(() => expect(staffApi.createWorker).toHaveBeenCalledTimes(1));
        const sent = vi.mocked(staffApi.createWorker).mock.calls[0]?.[0];
        expect(sent?.allow_duplicate_name).toBe(undefined);
    });

    it('draws the cards of a refusal that arrives anyway, and resends with the tick', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.createWorker)
            .mockRejectedValueOnce(
                new ApiError(409, {
                    detail: '«Петренко Іван» вже є в системі - табельний номер 014',
                    code: 'duplicate_name',
                    matches: [similarCard({ kind: 'same', full_name: 'Петренко Іван' })],
                }),
            )
            .mockResolvedValueOnce(created);
        renderPanel();

        await typeName(user, 'Петренко Іван');

        expect(await screen.findByText('Схожі люди вже є в системі')).toBeInTheDocument();
        // The sentence names who is there and the number — the half a foreman acts on.
        expect(screen.getByText(/табельний номер 014/)).toBeInTheDocument();
        // No dialog after the fact any more: the question is the tick on the form.
        expect(
            screen.queryByRole('button', { name: 'Так, це інша людина' }),
        ).not.toBeInTheDocument();

        await user.click(screen.getByRole('checkbox', { name: /Це інша людина/ }));
        await user.click(screen.getByRole('button', { name: SUBMIT }));

        await waitFor(() => expect(staffApi.createWorker).toHaveBeenCalledTimes(2));
        expect(vi.mocked(staffApi.createWorker).mock.calls[1]?.[0]).toMatchObject({
            allow_duplicate_name: true,
        });
    });

    it('keeps a refusal from an older server on the form, with nobody listed', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.createWorker).mockRejectedValueOnce(namesake());
        renderPanel();

        await typeName(user, 'Петренко Іван');

        expect(await screen.findByText('Схожі люди вже є в системі')).toBeInTheDocument();
        expect(screen.getByText(/табельний номер 014/)).toBeInTheDocument();
        expect(screen.getByRole('checkbox', { name: /Це інша людина/ })).not.toBeChecked();
        expect(staffApi.createWorker).toHaveBeenCalledTimes(1);
    });

    it('drops the refusal and the tick when the name is edited', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.createWorker).mockRejectedValueOnce(namesake());
        renderPanel();

        await typeName(user, 'Петренко Іван');
        await screen.findByText('Схожі люди вже є в системі');
        await user.type(screen.getByLabelText(NAME_FIELD), 'на');

        expect(screen.queryByText('Схожі люди вже є в системі')).not.toBeInTheDocument();
    });

    it('offers «Відновити з архіву» on an archived card to a holder of the right', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.findSimilar).mockResolvedValue({
            any: true,
            detail: null,
            matches: [similarCard({ archived: true, archive_reason: 'dismissed' })],
        });
        vi.mocked(adminApi.restoreWorker).mockResolvedValueOnce({
            status: 'success',
            data: { full_name: 'Петренко Іван Олегович', unique_code: '014', restored_to: 'staff' },
        } as Awaited<ReturnType<typeof adminApi.restoreWorker>>);
        renderPanel(false, { canRestore: true });

        await user.type(await screen.findByLabelText(NAME_FIELD), 'Петренко Іван');
        expect(await screen.findByText(/В архіві: звільнений/)).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Відновити з архіву' }));

        await waitFor(() => expect(adminApi.restoreWorker).toHaveBeenCalledWith(14));
        expect(
            await screen.findByText('Відновлено з архіву: Петренко Іван Олегович, № 014'),
        ).toBeInTheDocument();
    });

    it('says who may restore an archived card to a reader without the right', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.findSimilar).mockResolvedValue({
            any: true,
            detail: null,
            matches: [similarCard({ archived: true, archive_reason: 'duplicate' })],
        });
        renderPanel();

        await user.type(await screen.findByLabelText(NAME_FIELD), 'Петренко Іван');

        expect(await screen.findByText(/Повернути картку з архіву може/)).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Відновити з архіву' }),
        ).not.toBeInTheDocument();
    });

    it('opens a similar card where the screen opens people', async () => {
        const user = userEvent.setup();
        const onOpenPerson = vi.fn();
        vi.mocked(staffApi.findSimilar).mockResolvedValue({
            any: true,
            detail: null,
            matches: [similarCard()],
        });
        renderPanel(false, { onOpenPerson });

        await user.type(await screen.findByLabelText(NAME_FIELD), 'Петренко Іван');
        await user.click(await screen.findByRole('button', { name: 'Відкрити картку' }));

        expect(onOpenPerson).toHaveBeenCalledWith(14);
    });

    it('does not turn any other refusal into the similar-people block', async () => {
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
        expect(screen.queryByText('Схожі люди вже є в системі')).not.toBeInTheDocument();
        expect(staffApi.createWorker).toHaveBeenCalledTimes(1);
    });
});

describe('RegisterWorkerPanel says what the form is about to do', () => {
    beforeEach(() => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: [
                { value: 'solderer', label: 'Паяльщик' },
                { value: 'shift_lead', label: 'Керівник зміни' },
            ],
        });
        vi.mocked(staffApi.createWorker).mockReset();
    });

    it('says the post itself carries the base rights (D1)', async () => {
        renderPanel();

        // Awaited: the dictionary arrives from a query, and the <select> is on
        // screen with nothing but the placeholder in it until it does.
        await screen.findByRole('option', { name: 'Керівник зміни' });

        // One static sentence for every post — the dictionary no longer names
        // a bundle, because the post's own bundle IS its rights.
        expect(screen.getByText(/Посада сама несе базові права/)).toBeInTheDocument();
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
 * Embedding it in the create payload looked simpler until the similar-name
 * refusal: a 409 makes this form resend everything it sent, which would push
 * a multi-megabyte file over factory Wi-Fi a second time. So the file waits
 * for an id.
 */
describe('RegisterWorkerPanel and the photograph', () => {
    beforeEach(() => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: [{ value: 'solderer', label: 'Паяльщик' }],
        });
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
            crop: { x: 0, y: 0, size: 100 },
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

        // The similar-people question is still open, and a photograph
        // uploaded now would land on nobody.
        expect(await screen.findByText(/табельний номер 014/)).toBeInTheDocument();
        expect(adminApi.uploadWorkerPhoto).not.toHaveBeenCalled();
    });

    it('leaves the failed photograph on the row instead of in a toast', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.createWorker).mockResolvedValueOnce(created);
        vi.mocked(adminApi.uploadWorkerPhoto).mockRejectedValueOnce(
            new Error('Файл завеликий - оберіть фото до 10 МБ'),
        );
        renderPanel();

        await choosePhoto(user);
        await typeName(user, 'Петренко Іван');

        // Invariant 29 the other way round: the create really did go through,
        // and reporting it as a failure would have HR enter the person twice.
        expect(await screen.findByText(/табельний № 048/)).toBeInTheDocument();
        // And the half that did fail stays put. A toast said this for eight
        // seconds and then the screen looked exactly like success.
        expect(await screen.findByText(/Фото не збереглося/)).toBeVisible();
        expect(screen.getByRole('button', { name: 'Повторити' })).toBeVisible();
    });

    it('retries the photograph from the row, without re-entering the person', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.createWorker).mockResolvedValueOnce(created);
        vi.mocked(adminApi.uploadWorkerPhoto)
            .mockRejectedValueOnce(new Error("Помилка з'єднання"))
            .mockResolvedValueOnce({
                version: 1,
                bg_removed: true,
                crop: { x: 0, y: 0, size: 100 },
            });
        renderPanel();

        await choosePhoto(user);
        await typeName(user, 'Петренко Іван');
        await user.click(await screen.findByRole('button', { name: 'Повторити' }));

        await waitFor(() => expect(adminApi.uploadWorkerPhoto).toHaveBeenCalledTimes(2));
        // The retry must reach the person who was created, with the file the
        // form was holding at the time — the form itself was cleared long ago.
        expect(vi.mocked(adminApi.uploadWorkerPhoto).mock.calls[1]?.[0]).toBe(77);
        await waitFor(() =>
            expect(screen.queryByText(/Фото не збереглося/)).not.toBeInTheDocument(),
        );
    });

    it('does not refetch the roster until the photograph is stored', async () => {
        const user = userEvent.setup();
        let uploadDone: (() => void) | undefined;
        vi.mocked(staffApi.createWorker).mockResolvedValueOnce(created);
        vi.mocked(adminApi.uploadWorkerPhoto).mockImplementationOnce(
            () =>
                new Promise((resolve) => {
                    uploadDone = () =>
                        resolve({ version: 1, bg_removed: true, crop: { x: 0, y: 0, size: 100 } });
                }),
        );
        const invalidate = vi.spyOn(QueryClient.prototype, 'invalidateQueries');
        renderPanel();

        await choosePhoto(user);
        await typeName(user, 'Петренко Іван');
        await waitFor(() => expect(adminApi.uploadWorkerPhoto).toHaveBeenCalled());

        // The bug this pins: the roster used to be invalidated in the same
        // breath as the upload was fired, so the refetch answered with the
        // person as they were a moment earlier — no photograph — and that
        // answer is what every screen then drew.
        expect(invalidate).not.toHaveBeenCalled();

        uploadDone?.();
        await waitFor(() => expect(invalidate).toHaveBeenCalled());
        invalidate.mockRestore();
    });

    it('says so quietly when the background could not be removed', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.createWorker).mockResolvedValueOnce(created);
        vi.mocked(adminApi.uploadWorkerPhoto).mockResolvedValueOnce({
            version: 1,
            bg_removed: false,
            crop: { x: 0, y: 0, size: 100 },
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

    it('keeps «Додати до штату» free while the photograph is still uploading', async () => {
        // Batch «Г6»: awaiting the upload inside onSuccess kept the mutation
        // pending for the length of it, so the button sat disabled while a
        // photograph crossed the factory Wi-Fi and HR could not start typing
        // the next person (owner, 28.08.2026).
        const user = userEvent.setup();
        let uploadDone: (() => void) | undefined;
        vi.mocked(staffApi.createWorker).mockResolvedValueOnce(created);
        vi.mocked(adminApi.uploadWorkerPhoto).mockImplementationOnce(
            () =>
                new Promise((resolve) => {
                    uploadDone = () =>
                        resolve({ version: 1, bg_removed: true, crop: { x: 0, y: 0, size: 100 } });
                }),
        );
        renderPanel();

        await choosePhoto(user);
        await typeName(user, 'Петренко Іван');
        await waitFor(() => expect(adminApi.uploadWorkerPhoto).toHaveBeenCalled());

        // The person exists, the row says the picture is on its way, and the
        // form is ready for the next name.
        expect(screen.getByText(/Фото завантажується/)).toBeVisible();
        expect(screen.getByRole('button', { name: SUBMIT })).toBeEnabled();

        act(() => uploadDone?.());
        await waitFor(() =>
            expect(screen.queryByText(/Фото завантажується/)).not.toBeInTheDocument(),
        );
    });

    it('offers «Кадрування» on the row once the photograph is stored', async () => {
        // Batch «Г6»: fixing a crooked automatic crop used to mean finding the
        // person again in «Люди» — while HR is looking at the freshly uploaded
        // face right here.
        const user = userEvent.setup();
        vi.mocked(staffApi.createWorker).mockResolvedValueOnce(created);
        vi.mocked(adminApi.uploadWorkerPhoto).mockResolvedValueOnce({
            version: 3,
            bg_removed: true,
            crop: { x: 10, y: 20, size: 300 },
        });
        renderPanel();

        await choosePhoto(user);
        await typeName(user, 'Петренко Іван');

        await user.click(await screen.findByRole('button', { name: /Кадрування/ }));

        expect(await screen.findByText('Кадрування фото')).toBeVisible();
        // The uncropped frame at the stored version — re-cropping needs the
        // pixels outside the part that was kept. By src, not by role: the
        // editor's pictures are aria-hidden on purpose.
        const frame = document.querySelector<HTMLImageElement>(
            'img[src="/api/v1/admin/workers/77/photo/source?v=3"]',
        );
        expect(frame).not.toBeNull();

        // «Ж-16d»: somebody replaced the photograph from the person's card. The
        // sentence stands in the editor, which stays open.
        Object.defineProperty(frame, 'naturalWidth', { value: 400 });
        Object.defineProperty(frame, 'naturalHeight', { value: 400 });
        fireEvent.load(frame!);
        const changed = 'Фото вже замінили або видалили. Відкрийте картку ще раз.';
        vi.mocked(adminApi.recropWorkerPhoto).mockRejectedValueOnce(
            new ApiError(409, { detail: changed, code: 'photo_changed' }),
        );
        await user.click(screen.getByRole('button', { name: 'Зберегти кадр' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(changed);
        expect(screen.getByText('Кадрування фото')).toBeVisible();
        expect(adminApi.recropWorkerPhoto).toHaveBeenCalledWith(77, { x: 10, y: 20, size: 300 }, 3);

        // The row knows the old version alone, so it offers no second try that
        // the server would refuse for ever: the new picture is on the card.
        await user.click(screen.getByRole('button', { name: 'Скасувати' }));
        await waitFor(() => expect(screen.queryByText('Кадрування фото')).not.toBeInTheDocument());
        expect(screen.queryByRole('button', { name: /Кадрування/ })).not.toBeInTheDocument();
    });

    it('draws no «Кадрування» while the upload is still failed', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.createWorker).mockResolvedValueOnce(created);
        vi.mocked(adminApi.uploadWorkerPhoto).mockRejectedValueOnce(new Error("Помилка з'єднання"));
        renderPanel();

        await choosePhoto(user);
        await typeName(user, 'Петренко Іван');

        // There is no frame to crop yet; «Повторити» is the row's one offer.
        expect(await screen.findByRole('button', { name: 'Повторити' })).toBeVisible();
        expect(screen.queryByRole('button', { name: /Кадрування/ })).not.toBeInTheDocument();
    });
});

/**
 * «Офіційно» or «неофіційно», asked at the moment of hiring.
 *
 * This form is mounted twice: in the office, and on the foreman's «Штат» tab.
 * How the plant carries somebody on the books is the plant's tax exposure and
 * no part of a foreman's job, so the field rides on `export_salary` — the right
 * that already draws the office/shop-floor line — and a registration from the
 * tablet lands with the column empty, which is exactly what «До заповнення»
 * exists to catch.
 */
describe('RegisterWorkerPanel and how the plant employs somebody', () => {
    beforeEach(() => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: [{ value: 'solderer', label: 'Паяльщик' }],
        });
        vi.mocked(staffApi.createWorker).mockReset();
        vi.mocked(staffApi.createWorker).mockResolvedValue(created);
    });

    it('never shows the field to somebody who may not set it', async () => {
        renderPanel();

        expect(await screen.findByLabelText(NAME_FIELD)).toBeInTheDocument();
        expect(screen.queryByLabelText('Оформлення')).not.toBeInTheDocument();
    });

    it('sends null from the tablet, rather than guessing «офіційно»', async () => {
        const user = userEvent.setup();
        renderPanel();

        await typeName(user, 'Петренко Іван');

        await waitFor(() => expect(staffApi.createWorker).toHaveBeenCalled());
        const payload = vi.mocked(staffApi.createWorker).mock.calls[0]?.[0];
        expect(payload).toMatchObject({ employment_kind: null });
        // «Ж-11»: and no date. The server answers a foreman's kind or date
        // with the card's 403, so the tablet must send neither.
        expect(payload).not.toHaveProperty('employment_kind_since');
    });

    it('refuses to submit the office form until the question is answered', async () => {
        const user = userEvent.setup();
        renderPanel(true);

        await typeName(user, 'Петренко Іван');

        expect(await screen.findByText('Оберіть оформлення')).toBeInTheDocument();
        expect(staffApi.createWorker).not.toHaveBeenCalled();
    });

    it('sends the answer once it has one', async () => {
        const user = userEvent.setup();
        renderPanel(true);

        await user.type(await screen.findByLabelText(NAME_FIELD), 'Петренко Іван');
        await user.selectOptions(screen.getByLabelText('Оформлення'), 'unofficial');
        await user.click(screen.getByRole('button', { name: SUBMIT }));

        await waitFor(() => expect(staffApi.createWorker).toHaveBeenCalled());
        expect(vi.mocked(staffApi.createWorker).mock.calls[0]?.[0]).toMatchObject({
            employment_kind: 'unofficial',
        });
    });

    it('takes «Стажер» too, which is how most hires now start', async () => {
        // D2: the office carries a new hire as a paper trainee before deciding,
        // so this is the answer the form will get most often at registration.
        const user = userEvent.setup();
        renderPanel(true);

        await user.type(await screen.findByLabelText(NAME_FIELD), 'Петренко Іван');
        await user.selectOptions(screen.getByLabelText('Оформлення'), 'trainee');
        await user.click(screen.getByRole('button', { name: SUBMIT }));

        await waitFor(() => expect(staffApi.createWorker).toHaveBeenCalled());
        expect(vi.mocked(staffApi.createWorker).mock.calls[0]?.[0]).toMatchObject({
            employment_kind: 'trainee',
        });
    });
});

/**
 * «Ж-11» (P-233 D4): the date the kind counts from, asked at registration.
 * Today unless somebody types the order's day; sent only when typed, so an
 * untouched field leaves the server its own rule (today, or the first day).
 */
describe('RegisterWorkerPanel and the date of the kind', () => {
    const shift = (days: number): string => {
        const day = new Date();
        day.setDate(day.getDate() + days);
        const pad = (n: number) => String(n).padStart(2, '0');
        return `${day.getFullYear()}-${pad(day.getMonth() + 1)}-${pad(day.getDate())}`;
    };

    beforeEach(() => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: [{ value: 'solderer', label: 'Паяльщик' }],
        });
        vi.mocked(staffApi.createWorker).mockReset();
        vi.mocked(staffApi.createWorker).mockResolvedValue(created);
    });

    it('draws the date once a kind is picked, named by that kind', async () => {
        const user = userEvent.setup();
        renderPanel(true);

        await screen.findByLabelText(NAME_FIELD);
        expect(screen.queryByLabelText('Офіційно з')).not.toBeInTheDocument();

        await user.selectOptions(screen.getByLabelText('Оформлення'), 'official');
        expect(screen.getByLabelText('Офіційно з')).toHaveValue(typedDay(todayLocalISO()));
        expect(
            screen.getByText('Дата з наказу чи договору. Не пізніше сьогодні'),
        ).toBeInTheDocument();

        await user.selectOptions(screen.getByLabelText('Оформлення'), 'trainee');
        expect(screen.getByLabelText('Стажується з')).toBeInTheDocument();
        expect(screen.getByText('Перший день стажування. Не пізніше сьогодні')).toBeInTheDocument();
        expect(
            screen.queryByText('Дата з наказу чи договору. Не пізніше сьогодні'),
        ).not.toBeInTheDocument();
        expect(screen.queryByLabelText('Офіційно з')).not.toBeInTheDocument();
    });

    it('sends no date when nobody touched it', async () => {
        const user = userEvent.setup();
        renderPanel(true);

        await user.type(await screen.findByLabelText(NAME_FIELD), 'Петренко Іван');
        await user.selectOptions(screen.getByLabelText('Оформлення'), 'unofficial');
        await user.click(screen.getByRole('button', { name: SUBMIT }));

        await waitFor(() => expect(staffApi.createWorker).toHaveBeenCalled());
        const payload = vi.mocked(staffApi.createWorker).mock.calls[0]?.[0];
        expect(payload).toMatchObject({ employment_kind: 'unofficial' });
        expect(payload).not.toHaveProperty('employment_kind_since');
    });

    it('sends the day somebody typed from the order', async () => {
        const user = userEvent.setup();
        renderPanel(true);
        const orderDay = shift(-10);

        await user.type(await screen.findByLabelText(NAME_FIELD), 'Петренко Іван');
        await user.selectOptions(screen.getByLabelText('Оформлення'), 'official');
        enterDay(screen.getByLabelText('Офіційно з'), orderDay);
        await user.click(screen.getByRole('button', { name: SUBMIT }));

        await waitFor(() => expect(staffApi.createWorker).toHaveBeenCalled());
        expect(vi.mocked(staffApi.createWorker).mock.calls[0]?.[0]).toMatchObject({
            employment_kind: 'official',
            employment_kind_since: orderDay,
        });
    });

    it('hides the date and sends none with a first day ahead', async () => {
        const user = userEvent.setup();
        renderPanel(true);

        await user.type(await screen.findByLabelText(NAME_FIELD), 'Петренко Іван');
        await user.selectOptions(screen.getByLabelText('Оформлення'), 'official');
        enterDay(screen.getByLabelText('Офіційно з'), shift(-3));
        enterDay(screen.getByLabelText('Дата виходу (необов’язково)'), shift(4));

        expect(screen.queryByLabelText('Офіційно з')).not.toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: SUBMIT }));

        await waitFor(() => expect(staffApi.createWorker).toHaveBeenCalled());
        const payload = vi.mocked(staffApi.createWorker).mock.calls[0]?.[0];
        expect(payload).toMatchObject({ employment_kind: 'official', starts_on: shift(4) });
        expect(payload).not.toHaveProperty('employment_kind_since');
    });

    it('refuses a later day under the field, in the server words', async () => {
        const user = userEvent.setup();
        renderPanel(true);

        await user.type(await screen.findByLabelText(NAME_FIELD), 'Петренко Іван');
        await user.selectOptions(screen.getByLabelText('Оформлення'), 'official');
        enterDay(screen.getByLabelText('Офіційно з'), shift(2));
        await user.click(screen.getByRole('button', { name: SUBMIT }));

        expect(
            await screen.findByText(
                'Дата оформлення не може бути пізніше за сьогодні. Вкажіть дату з наказу чи договору, а майбутній перший день - у полі «Дата виходу».',
            ),
        ).toBeInTheDocument();
        expect(staffApi.createWorker).not.toHaveBeenCalled();
    });

    it('never draws it for somebody who may not set the kind', async () => {
        renderPanel();

        await screen.findByLabelText(NAME_FIELD);
        expect(screen.queryByLabelText('Офіційно з')).not.toBeInTheDocument();
        expect(screen.getByText('По батькові - якщо є')).toBeInTheDocument();
    });
});

/**
 * «Ж-11b» (P-239 D3): below full authority the date reaches back at most a
 * week. The server names the earliest day (check-session's
 * `guards.employment.earliest_since`); the form draws it as the field's `min`
 * and the line under it, and a day the server still refuses stays in the
 * field with the server's sentence under it.
 */
describe('RegisterWorkerPanel and the week back for an HR-shaped session («Ж-11b»)', () => {
    const FLOOR = '2026-12-11';
    const FLOOR_LINE = 'Не раніше ніж 11.12.2026. Давнішу дату ставить директор або програміст.';
    const REFUSAL =
        'Дату оформлення раніше ніж 11.12.2026 ставить директор або програміст. Ви можете поставити дату від 11.12.2026 до сьогодні; для давнішої напишіть їм, кого і з якого дня.';
    let restore: () => void = () => undefined;

    beforeEach(() => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: [{ value: 'solderer', label: 'Паяльщик' }],
        });
        vi.mocked(staffApi.createWorker).mockReset();
        vi.mocked(staffApi.createWorker).mockResolvedValue(created);
        restore = lendShowPicker();
    });

    afterEach(() => restore());

    it('draws the floor as the calendar min and says it under the field', async () => {
        const user = userEvent.setup();
        renderPanel(true, { earliestKindSince: FLOOR });

        await screen.findByLabelText(NAME_FIELD);
        await user.selectOptions(screen.getByLabelText('Оформлення'), 'official');

        const field = screen.getByLabelText('Офіційно з');
        const calendar = field.parentElement?.querySelector('input[type="date"]');
        expect(calendar).toHaveAttribute('min', FLOOR);
        expect(
            screen.getByText(`Дата з наказу чи договору. Не пізніше сьогодні. ${FLOOR_LINE}`),
        ).toBeInTheDocument();
    });

    it('says no floor for full authority', async () => {
        const user = userEvent.setup();
        renderPanel(true, { earliestKindSince: null });

        await screen.findByLabelText(NAME_FIELD);
        await user.selectOptions(screen.getByLabelText('Оформлення'), 'official');

        const field = screen.getByLabelText('Офіційно з');
        expect(field.parentElement?.querySelector('input[type="date"]')).not.toHaveAttribute('min');
        expect(screen.queryByText(FLOOR_LINE, { exact: false })).not.toBeInTheDocument();
    });

    it('keeps a refused day in the field with the server sentence under it', async () => {
        const user = userEvent.setup();
        vi.mocked(staffApi.createWorker).mockRejectedValueOnce(
            new ApiError(403, { detail: REFUSAL }),
        );
        renderPanel(true, { earliestKindSince: FLOOR });

        await user.type(await screen.findByLabelText(NAME_FIELD), 'Петренко Іван');
        await user.selectOptions(screen.getByLabelText('Оформлення'), 'official');
        enterDay(screen.getByLabelText('Офіційно з'), '2026-12-01');
        await user.click(screen.getByRole('button', { name: SUBMIT }));

        const field = screen.getByLabelText('Офіційно з');
        await waitFor(() => expect(field).toHaveAttribute('aria-invalid', 'true'));
        expect(field).toHaveValue(typedDay('2026-12-01'));
        expect(screen.getAllByText(REFUSAL).length).toBeGreaterThan(0);
        expect(screen.getByLabelText(NAME_FIELD)).toHaveValue('Петренко Іван');
    });
});

/**
 * The owner, 11.09.2026: a trainee post should put «Стажер» in «Оформлення».
 * A suggestion only — the two columns stay independent (docs/database.md), so
 * an answer already given is never overwritten.
 */
describe('RegisterWorkerPanel and a trainee post', () => {
    const SUGGESTED =
        'Посада стажерська - оформлення підставлено як «Стажер». Змініть, якщо на папері інакше.';

    beforeEach(() => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: [
                { value: 'solderer', label: 'Паяльщик' },
                { value: 'trainee_solderer', label: 'Стажер паяльщик', is_trainee: true },
            ],
        });
        vi.mocked(staffApi.createWorker).mockReset();
        vi.mocked(staffApi.createWorker).mockResolvedValue(created);
    });

    async function pickTraineePost(user: ReturnType<typeof userEvent.setup>) {
        // The dropdown stays disabled until the dictionary lands.
        await screen.findByRole('option', { name: 'Стажер паяльщик' });
        await waitFor(() => expect(screen.getByLabelText(/^Посада/)).toBeEnabled());
        await user.selectOptions(screen.getByLabelText(/^Посада/), 'trainee_solderer');
    }

    it('fills an empty «Оформлення» with «Стажер», says so, and sends it', async () => {
        const user = userEvent.setup();
        renderPanel(true);

        await user.type(await screen.findByLabelText(NAME_FIELD), 'Петренко Іван');
        await pickTraineePost(user);

        expect(screen.getByLabelText('Оформлення')).toHaveValue('trainee');
        expect(screen.getByText(SUGGESTED)).toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: SUBMIT }));
        await waitFor(() => expect(staffApi.createWorker).toHaveBeenCalled());
        expect(vi.mocked(staffApi.createWorker).mock.calls[0]?.[0]).toMatchObject({
            specialization: 'trainee_solderer',
            employment_kind: 'trainee',
        });
    });

    it('never overwrites an answer already given, and says the mismatch is allowed', async () => {
        const user = userEvent.setup();
        renderPanel(true);

        await user.selectOptions(await screen.findByLabelText('Оформлення'), 'official');
        await pickTraineePost(user);

        expect(screen.getByLabelText('Оформлення')).toHaveValue('official');
        expect(
            screen.getByText('Посада стажерська, а оформлення - «Офіційно». Це дозволено.'),
        ).toBeInTheDocument();
        expect(screen.queryByText(SUGGESTED)).not.toBeInTheDocument();
    });

    it('fills nothing in on the tablet, where the field is not drawn', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.type(await screen.findByLabelText(NAME_FIELD), 'Петренко Іван');
        await pickTraineePost(user);
        await user.click(screen.getByRole('button', { name: SUBMIT }));

        await waitFor(() => expect(staffApi.createWorker).toHaveBeenCalled());
        expect(vi.mocked(staffApi.createWorker).mock.calls[0]?.[0]).toMatchObject({
            specialization: 'trainee_solderer',
            employment_kind: null,
        });
    });
});

/**
 * «Аватарка мерцает, пока набираешь ПІБ» — the owner, 28.08.2026.
 *
 * The circle takes both its letters and its tint from the name, so it repainted
 * on every keystroke a few centimetres from the field being typed in. The
 * preview is worth keeping; watching it churn on the way to the answer is not.
 */
describe('RegisterWorkerPanel and the preview circle', () => {
    beforeEach(() => {
        // `shouldAdvanceTime`: react-query and testing-library both wait on
        // real timers, so a frozen clock hangs the render before a single
        // keystroke. The pause under test is still driven explicitly below.
        vi.useFakeTimers({ shouldAdvanceTime: true });
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: [{ value: 'solderer', label: 'Паяльщик' }],
        });
    });
    afterEach(() => vi.useRealTimers());

    it('stays neutral while a name is being typed, and settles when it stops', async () => {
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
        renderPanel();

        // One keystroke, then the assertion — how many letters follow is the
        // hook's own test (useIdleValue). What matters here is that the very
        // first one does not paint: a leading edge would put «П» on screen
        // instantly and then change it, which is the flicker plus a step.
        await user.type(await screen.findByLabelText(NAME_FIELD), 'П');
        expect(screen.getByText('?')).toBeInTheDocument();

        await user.type(screen.getByLabelText(NAME_FIELD), 'етренко Іван');
        await act(async () => {
            vi.advanceTimersByTime(1200);
            await Promise.resolve();
        });

        expect(screen.getByText('ПІ')).toBeInTheDocument();
        expect(screen.queryByText('?')).not.toBeInTheDocument();
    });

    it('empties with the field rather than a second after it', async () => {
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
        renderPanel();

        await user.type(await screen.findByLabelText(NAME_FIELD), 'Петренко Іван');
        await act(async () => {
            vi.advanceTimersByTime(1200);
            await Promise.resolve();
        });
        expect(screen.getByText('ПІ')).toBeInTheDocument();

        await user.clear(screen.getByLabelText(NAME_FIELD));

        // A cleared field is not «still typing»: this is the shape of the form
        // right after a save, and holding the last person's initials over a
        // blank form is the very thing the pause was added to prevent.
        expect(screen.getByText('?')).toBeInTheDocument();
    });
});

/**
 * Registration is judged one step more strictly than a post change on somebody
 * who already exists, and the form has to show it.
 *
 * `assert_registrable_bundle` (services/admin_posts.py) refuses a bundle
 * «рівний вашому або вищий» from ANY registrar, the top tier included: a card
 * is created below whoever creates it and promoted afterwards, where the role
 * journal records the promotion. Since «Ж-1b» «Довідник посад» carries
 * «Директор», so this dropdown offers a post nobody in the plant may register
 * straight onto — and said nothing about it until the option was picked and the
 * form answered 403.
 */
describe('RegisterWorkerPanel and the registration ladder', () => {
    const ORG_CHART = [
        { value: 'solderer', label: 'Паяльщик', default_role_code: 'post_1', default_role_rank: 0 },
        { value: 'director', label: 'Директор', default_role_code: 'post_2', default_role_rank: 6 },
        {
            value: 'shift_supervisor',
            label: 'Керівник зміни',
            default_role_code: 'post_3',
            default_role_rank: 5,
        },
    ];

    it("greys the post equal to the registrar's own rank, the director included", async () => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: ORG_CHART,
            viewerRank: 6,
        });
        renderPanel();

        expect(
            await screen.findByRole('option', { name: 'Директор (права рівні вашим або вищі)' }),
        ).toBeDisabled();
        // Rank 5 is strictly below him, so it stays a real choice — the form is
        // how a new «Керівник зміни» is put on the roster in the first place.
        expect(screen.getByRole('option', { name: 'Керівник зміни' })).toBeEnabled();
    });

    it('greys both of them for the HR manager', async () => {
        vi.mocked(staffApi.getSpecializations).mockResolvedValue({
            posts: ORG_CHART,
            viewerRank: 4,
        });
        renderPanel();

        expect(
            await screen.findByRole('option', { name: 'Директор (права рівні вашим або вищі)' }),
        ).toBeDisabled();
        expect(
            screen.getByRole('option', { name: 'Керівник зміни (права рівні вашим або вищі)' }),
        ).toBeDisabled();
        expect(screen.getByRole('option', { name: 'Паяльщик' })).toBeEnabled();
    });
});
