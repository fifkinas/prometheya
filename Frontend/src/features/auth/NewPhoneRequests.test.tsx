/**
 * «Нові телефони» as the chief and the foreman answer them («СК-30»): two steps,
 * replace as the primary answer, and a refused answer is said and leaves the row.
 */

import { onlineManager, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import type { PhoneAnswerResult, PhoneRequest } from '@/api/phones.schema';
import { ToastProvider } from '@/components/ui';

import NewPhoneRequests from './NewPhoneRequests';

function request(over: Partial<PhoneRequest> = {}): PhoneRequest {
    return {
        request_id: 'req-1',
        worker_id: 7,
        worker_name: 'Коваль Ірина',
        spec_order: 5,
        label: 'Android · Chrome',
        place: 'стіл A-1',
        asked_at: '2026-11-02T08:00:00+02:00',
        ...over,
    };
}

function renderList(requests: PhoneRequest[], answerFn = vi.fn()) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidate = vi.spyOn(client, 'invalidateQueries');
    const view = render(
        <QueryClientProvider client={client}>
            <ToastProvider>
                <NewPhoneRequests requests={requests} answerFn={answerFn} queryKey={['probe']} />
            </ToastProvider>
        </QueryClientProvider>,
    );
    return { ...view, answerFn, invalidate };
}

const TRUSTED: PhoneAnswerResult = { status: 'success', result: 'trusted', replaced: 1 };

describe('NewPhoneRequests', () => {
    it('draws nothing when nobody is asking', () => {
        const { container } = renderList([]);
        expect(container).toBeEmptyDOMElement();
    });

    it('names the person, the phone and the place, and offers the two first answers', () => {
        renderList([request()]);
        expect(
            screen.getByText('Нові телефони: Коваль Ірина — Android · Chrome, стіл A-1'),
        ).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Це він/вона' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Відхилити' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Замінити телефон' })).toBeNull();
    });

    it('a yes trusts nothing by itself: it opens replace or add', async () => {
        const answerFn = vi.fn().mockResolvedValue(TRUSTED);
        const { invalidate } = renderList([request()], answerFn);
        const user = userEvent.setup();

        await user.click(screen.getByRole('button', { name: 'Це він/вона' }));
        expect(answerFn).not.toHaveBeenCalled();

        await user.click(screen.getByRole('button', { name: 'Замінити телефон' }));
        expect(answerFn).toHaveBeenCalledWith('req-1', 'replace');
        expect(await screen.findByText(/старих телефонів забуто: 1/)).toBeInTheDocument();
        expect(invalidate).toHaveBeenCalledWith({ queryKey: ['probe'] });
    });

    it('«Додати другий» and «Відхилити» send their own answers', async () => {
        const answerFn = vi
            .fn()
            .mockResolvedValue({ status: 'success', result: 'trusted', replaced: 0 });
        renderList([request()], answerFn);
        const user = userEvent.setup();

        await user.click(screen.getByRole('button', { name: 'Це він/вона' }));
        await user.click(screen.getByRole('button', { name: 'Додати другий' }));
        expect(answerFn).toHaveBeenLastCalledWith('req-1', 'add');

        answerFn.mockResolvedValue({ status: 'success', result: 'denied', replaced: 0 });
        await user.click(await screen.findByRole('button', { name: 'Відхилити' }));
        expect(answerFn).toHaveBeenLastCalledWith('req-1', 'deny');
        expect(await screen.findByText(/вхід з нового телефону відхилено/)).toBeInTheDocument();
    });

    it("a refused answer says the server's sentence, keeps the row and reads the list again", async () => {
        const answerFn = vi
            .fn()
            .mockRejectedValue(new ApiError(409, { detail: 'На цей запит уже відповіли' }));
        const { invalidate } = renderList([request()], answerFn);
        const user = userEvent.setup();

        await user.click(screen.getByRole('button', { name: 'Відхилити' }));

        expect(await screen.findByText('На цей запит уже відповіли')).toBeInTheDocument();
        expect(screen.getByText(/Нові телефони: Коваль Ірина/)).toBeInTheDocument();
        expect(screen.queryByText(/вхід з нового телефону відхилено/)).toBeNull();
        expect(invalidate).toHaveBeenCalledWith({ queryKey: ['probe'] });
    });

    it('an answer pressed offline fails now, instead of firing by itself on reconnect', async () => {
        const answerFn = vi.fn().mockRejectedValue(new Error("Немає зв'язку із сервером"));
        onlineManager.setOnline(false);
        try {
            renderList([request()], answerFn);
            await userEvent.setup().click(screen.getByRole('button', { name: 'Відхилити' }));
            expect(await screen.findByText("Немає зв'язку із сервером")).toBeInTheDocument();
            expect(answerFn).toHaveBeenCalledTimes(1);
        } finally {
            onlineManager.setOnline(true);
        }
    });

    it('orders people through the comparator, not in the order they asked', () => {
        renderList([
            request({ request_id: 'b', worker_id: 2, worker_name: 'Яременко Олег' }),
            request({ request_id: 'a', worker_id: 1, worker_name: 'Іваненко Анна' }),
        ]);
        const rows = within(screen.getByRole('list')).getAllByRole('listitem');
        expect(rows[0]).toHaveTextContent('Іваненко Анна');
        expect(rows[1]).toHaveTextContent('Яременко Олег');
    });

    it('the post comes before the surname', () => {
        renderList([
            request({ request_id: 'a', worker_id: 1, worker_name: 'Іваненко Анна', spec_order: 2 }),
            request({ request_id: 'b', worker_id: 2, worker_name: 'Яременко Олег', spec_order: 1 }),
        ]);
        const rows = within(screen.getByRole('list')).getAllByRole('listitem');
        expect(rows[0]).toHaveTextContent('Яременко Олег');
        expect(rows[1]).toHaveTextContent('Іваненко Анна');
    });

    it('a row with no place yet does not end on a stray comma', () => {
        renderList([request({ place: null })]);
        expect(
            screen.getByText('Нові телефони: Коваль Ірина — Android · Chrome'),
        ).toBeInTheDocument();
    });
});
