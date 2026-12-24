import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from 'vitest';

import { transfersInFlight } from '@/lib/transfers';

import {
    ApiError,
    MAX_UPLOAD_BYTES,
    NOT_SENT_OFFLINE,
    announcePromotionPending,
    api,
    expectSessionDeath,
    setPromotionPendingHandler,
    setSessionExpiredHandler,
    type PromotionPending,
} from './client';

/**
 * The global 401 handler.
 *
 * A dead session used to be invisible: every panel kept its empty tables and
 * the person had no way to learn they had been signed out short of reloading
 * (owner report, 19.08.2026). The catch is that 401 is also an ordinary answer
 * on the login routes, and signing somebody out there would break the one flow
 * trying to sign them in.
 */
function answer(status: number, body: unknown = {}) {
    return vi.fn().mockResolvedValue({
        ok: status >= 200 && status < 300,
        status,
        json: () => Promise.resolve(body),
        blob: () => Promise.resolve(new Blob()),
    });
}

let onExpired: Mock<() => void>;

beforeEach(() => {
    onExpired = vi.fn<() => void>();
    setSessionExpiredHandler(onExpired);
});

afterEach(() => {
    setSessionExpiredHandler(null);
    setPromotionPendingHandler(null);
    expectSessionDeath(false);
    vi.unstubAllGlobals();
    vi.useRealTimers();
});

describe('session death reporting', () => {
    it('reports a 401 on a route only a signed-in session can reach', async () => {
        vi.stubGlobal('fetch', answer(401, { detail: 'Недійсний токен' }));

        await expect(api.get('/api/v1/admin/workers')).rejects.toBeInstanceOf(ApiError);

        expect(onExpired).toHaveBeenCalledTimes(1);
    });

    it('stays quiet when the worker login rejects a stale QR code', async () => {
        vi.stubGlobal('fetch', answer(401, { detail: 'QR-код недійсний або застарів.' }));

        await expect(api.post('/api/v1/auth/login', {})).rejects.toBeInstanceOf(ApiError);

        expect(onExpired).not.toHaveBeenCalled();
    });

    it('stays quiet while the foreman is still proving who he is', async () => {
        vi.stubGlobal('fetch', answer(401, { detail: 'Невірний пароль' }));

        await expect(api.post('/api/v1/foreman/auth-status/abc')).rejects.toBeInstanceOf(ApiError);

        expect(onExpired).not.toHaveBeenCalled();
    });

    /**
     * 403 is «you may not», not «who are you» — the LAN gate and the permission
     * guards answer with it, and neither means the cookie died. Signing the
     * person out there would log the whole plant off the moment somebody opened
     * a screen their role does not cover.
     */
    it('leaves a 403 alone', async () => {
        vi.stubGlobal('fetch', answer(403, { detail: 'Недостатньо прав' }));

        await expect(api.get('/api/v1/admin/workers')).rejects.toBeInstanceOf(ApiError);

        expect(onExpired).not.toHaveBeenCalled();
    });

    it('reports a 401 from a report download too', async () => {
        vi.stubGlobal('fetch', answer(401, { detail: 'Час дії токена вичерпано' }));

        await expect(
            api.download('/api/v1/admin/export/workers', 'staff.xlsx'),
        ).rejects.toBeInstanceOf(ApiError);

        expect(onExpired).toHaveBeenCalledTimes(1);
    });

    it('does not fall over once the handler is gone', async () => {
        setSessionExpiredHandler(null);
        vi.stubGlobal('fetch', answer(401));

        await expect(api.get('/api/v1/admin/workers')).rejects.toBeInstanceOf(ApiError);
    });
});

/**
 * «Х-4» (08.10.2026): a promotion into a password post keeps the session, and
 * every route but the promotion's own answers 403 `promotion_pending` until the
 * password and the bot are in place. That 403 is what opens the promotion
 * screen; any other 403 is «you may not» and must open nothing.
 */
describe('a pending promotion', () => {
    let onPending: Mock<(pending: PromotionPending) => void>;

    beforeEach(() => {
        onPending = vi.fn<(pending: PromotionPending) => void>();
        setPromotionPendingHandler(onPending);
    });

    it('opens the promotion screen on the 403 that names it', async () => {
        vi.stubGlobal(
            'fetch',
            answer(403, {
                detail: 'Вас підвищено до «Старший зварник»',
                code: 'promotion_pending',
                step: 'password',
                post: 'Старший зварник',
                reset: false,
            }),
        );

        await expect(api.get('/api/v1/auth/profile')).rejects.toBeInstanceOf(ApiError);

        expect(onPending).toHaveBeenCalledWith({
            step: 'password',
            post: 'Старший зварник',
            reset: false,
        });
        expect(onExpired).not.toHaveBeenCalled();
    });

    it('opens nothing on an ordinary 403', async () => {
        vi.stubGlobal('fetch', answer(403, { detail: 'Недостатньо прав' }));

        await expect(api.get('/api/v1/admin/workers')).rejects.toBeInstanceOf(ApiError);

        expect(onPending).not.toHaveBeenCalled();
    });

    it('opens nothing for a step it does not know', async () => {
        vi.stubGlobal('fetch', answer(403, { code: 'promotion_pending', step: 'confirm' }));

        await expect(api.get('/api/v1/auth/profile')).rejects.toBeInstanceOf(ApiError);

        expect(onPending).not.toHaveBeenCalled();
    });

    it('is told by the session check too, which answers inside a 200', () => {
        announcePromotionPending({ step: 'telegram', post: 'Старший паяльщик', reset: false });

        expect(onPending).toHaveBeenCalledWith({
            step: 'telegram',
            post: 'Старший паяльщик',
            reset: false,
        });
    });

    it('holds the session handler while the Telegram button mints the next cookie', async () => {
        expectSessionDeath(true);
        vi.stubGlobal('fetch', answer(401, { detail: 'Сесія недійсна' }));

        await expect(api.get('/api/v1/admin/workers')).rejects.toBeInstanceOf(ApiError);

        expect(onExpired).not.toHaveBeenCalled();
    });
});

/**
 * The deadline on every request.
 *
 * On 24.08.2026 the plant stood still looking at a spinner. The server's DHCP
 * lease had moved it off 192.168.0.109 while the router kept forwarding 80/443
 * to that address, so packets went nowhere — and nowhere is the failure TCP is
 * slowest to admit. There was no timeout in this file, so the promise stayed
 * unsettled, `useSessionQuery` stayed `isLoading`, and «Перевіряємо сесію» ran
 * for ever. The error screen with «Спробувати ще раз» existed the whole time
 * and was simply unreachable.
 */
function neverAnswers() {
    return vi.fn((_url: string, init?: RequestInit) => {
        return new Promise<Response>((_resolve, reject) => {
            // What a real fetch does when its signal fires. A mock that just
            // hangs would hang the test instead of proving anything.
            init?.signal?.addEventListener('abort', () =>
                reject(new DOMException('The operation was aborted.', 'AbortError')),
            );
        });
    });
}

/**
 * What a refused field actually says on screen.
 *
 * Pydantic prefixes whatever a validator raised with «Value error, », so the
 * Ukrainian sentence written for the person arrived in the toast wearing an
 * English apology in front of it. The strip lives in the ApiError constructor
 * rather than in any one panel: every 422 in this system carries the same
 * prefix, and the repair belongs where the message is first read.
 */
describe('reading a refused field', () => {
    it('drops the pydantic prefix and keeps the sentence the constraint wrote', async () => {
        vi.stubGlobal(
            'fetch',
            answer(422, {
                detail: [
                    {
                        msg: 'Value error, Темп мовлення цього оголошення — від 60 до 110 %, або порожньо (як загальний)',
                    },
                ],
            }),
        );

        await expect(api.post('/api/v1/audio/preview-text', {})).rejects.toThrow(
            'Темп мовлення цього оголошення — від 60 до 110 %, або порожньо (як загальний)',
        );
    });

    it('leaves a sentence that never carried the prefix alone', async () => {
        vi.stubGlobal('fetch', answer(422, { detail: [{ msg: 'Вкажіть назву набору прав' }] }));

        await expect(api.post('/api/v1/admin/roles', {})).rejects.toThrow(
            'Вкажіть назву набору прав',
        );
    });

    it('still reads a plain string refusal, which is most of them', async () => {
        vi.stubGlobal('fetch', answer(403, { detail: 'Недостатньо прав' }));

        await expect(api.get('/api/v1/admin/workers')).rejects.toThrow('Недостатньо прав');
    });
});

describe('request deadline', () => {
    it('gives up on a server that accepts the connection and never answers', async () => {
        vi.useFakeTimers();
        vi.stubGlobal('fetch', neverAnswers());

        const pending = api.get('/api/v1/auth/check');
        const settled = expect(pending).rejects.toThrow('Сервер не відповідає');

        await vi.advanceTimersByTimeAsync(20_000);
        await settled;
    });

    it('holds on right up to the deadline', async () => {
        vi.useFakeTimers();
        vi.stubGlobal('fetch', neverAnswers());

        let done = false;
        const pending = api.get('/api/v1/auth/check').catch(() => {
            done = true;
        });

        await vi.advanceTimersByTimeAsync(19_000);
        expect(done, 'a healthy-but-slow answer must not be cut off early').toBe(false);

        await vi.advanceTimersByTimeAsync(2_000);
        await pending;
        expect(done).toBe(true);
    });

    /**
     * A report is a transfer, not a JSON document, and nginx gives it
     * `proxy_read_timeout 300s`. Cutting it off at the JSON budget would abort
     * an export the server is still happily generating.
     */
    it('gives a report download the transfer budget, not the JSON one', async () => {
        vi.useFakeTimers();
        vi.stubGlobal('fetch', neverAnswers());

        let done = false;
        const pending = api.download('/api/v1/admin/export/workers', 'staff.xlsx').catch(() => {
            done = true;
        });

        await vi.advanceTimersByTimeAsync(60_000);
        expect(done, 'an Excel export must outlive the 20 s JSON deadline').toBe(false);

        await vi.advanceTimersByTimeAsync(250_000);
        await pending;
        expect(done).toBe(true);
    });

    it('lets one slow route ask for more time without raising the floor', async () => {
        vi.useFakeTimers();
        vi.stubGlobal('fetch', neverAnswers());

        let done = false;
        const pending = api.get('/api/v1/director/summary', { timeoutMs: 60_000 }).catch(() => {
            done = true;
        });

        await vi.advanceTimersByTimeAsync(30_000);
        expect(done).toBe(false);

        await vi.advanceTimersByTimeAsync(31_000);
        await pending;
        expect(done).toBe(true);
    });

    /**
     * The caller's own signal still works — it is merged into the deadline
     * rather than replaced by it — and it is reported as a connection failure,
     * because nothing timed out: somebody cancelled.
     */
    it("honours a caller's own abort signal", async () => {
        vi.stubGlobal('fetch', neverAnswers());

        const controller = new AbortController();
        const pending = api.get('/api/v1/admin/workers', { signal: controller.signal });
        const settled = expect(pending).rejects.toThrow("Помилка з'єднання з сервером");

        controller.abort();
        await settled;
    });

    /**
     * «АУ-1»: with the device itself offline nothing has left it, so the
     * sentence says exactly that and what to do. The judgement is made as the
     * request starts: a link lost halfway may have taken the request with it.
     */
    it('a write started offline says nothing was sent, and to try again', async () => {
        const online = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
        vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));

        await expect(api.post('/api/v1/production/units', {})).rejects.toThrow(NOT_SENT_OFFLINE);
        // A read sends nothing anybody would repeat by hand.
        await expect(api.get('/api/v1/admin/workers')).rejects.toThrow(
            "Помилка з'єднання з сервером",
        );
        online.mockRestore();
    });

    /**
     * A truly offline fetch fails at once. One that ran its whole time was in
     * the air, whatever the browser said as it started, so the server may have
     * the print or the movement already.
     */
    it('a write that ran out its deadline never claims that nothing was sent', async () => {
        vi.useFakeTimers();
        const online = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
        vi.stubGlobal(
            'fetch',
            vi.fn().mockImplementation(
                (_url: string, init: RequestInit) =>
                    new Promise((_resolve, reject) => {
                        init.signal?.addEventListener('abort', () =>
                            reject(new DOMException('aborted', 'AbortError')),
                        );
                    }),
            ),
        );

        const settled = expect(api.post('/api/v1/production/units', {})).rejects.toThrow(
            'Сервер не відповідає',
        );
        await vi.advanceTimersByTimeAsync(120_000);
        await settled;
        online.mockRestore();
    });

    it('a link lost on the way does not claim that nothing was sent', async () => {
        const online = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(true);
        vi.stubGlobal(
            'fetch',
            vi.fn().mockImplementation(() => {
                online.mockReturnValue(false);
                return Promise.reject(new TypeError('Failed to fetch'));
            }),
        );

        await expect(api.post('/api/v1/production/units', {})).rejects.toThrow(
            "Помилка з'єднання з сервером",
        );
        online.mockRestore();
    });

    /**
     * These tablets are not reloaded for weeks — the same reason the object URL
     * in downloadFile is revoked in a `finally`. A settled request that leaves
     * its timer running is a leak that only shows up after a long shift.
     */
    it('leaves no timer running behind a request that succeeded', async () => {
        vi.useFakeTimers();
        vi.stubGlobal('fetch', answer(200, { status: 'ok' }));

        await api.get('/api/v1/auth/check');

        expect(vi.getTimerCount()).toBe(0);
    });

    it('leaves no timer running behind a request the server refused', async () => {
        vi.useFakeTimers();
        vi.stubGlobal('fetch', answer(403, { detail: 'Недостатньо прав' }));

        await expect(api.get('/api/v1/admin/workers')).rejects.toBeInstanceOf(ApiError);

        expect(vi.getTimerCount()).toBe(0);
    });
});

/**
 * Carrying a file, which is the one thing every other helper here cannot do.
 *
 * Two failure modes are worth a test each, and both bit before: a hand-written
 * `Content-Type` (which loses the multipart boundary and makes the server
 * refuse a perfectly good photograph), and nginx's HTML 413 (which
 * `response.json()` cannot parse, so the person is told the connection failed).
 */
describe('uploading a file', () => {
    const aFile = (size = 10) =>
        new File([new Uint8Array(size)], 'face.png', { type: 'image/png' });

    it('lets the browser write the multipart header itself', async () => {
        const fetchMock = answer(200, { status: 'success', data: { version: 1 } });
        vi.stubGlobal('fetch', fetchMock);

        await api.upload('/api/v1/admin/workers/7/photo', aFile(), { field: 'photo' });

        const init = fetchMock.mock.calls[0]![1] as RequestInit;
        // Not «no Content-Type header at all» by accident — the boundary token
        // is generated with the FormData and only fetch knows it.
        expect(init.headers).toBeUndefined();
        expect(init.body).toBeInstanceOf(FormData);
        expect((init.body as FormData).get('photo')).toBeInstanceOf(File);
    });

    it('sends a PUT when what is being uploaded replaces something', async () => {
        // The gong: there is exactly one, and a second upload takes its place
        // rather than joining a collection. The verb is read out of the
        // options rather than left to whichever object literal spreads last.
        const fetchMock = answer(200, { status: 'success', message: 'Гонг замінено' });
        vi.stubGlobal('fetch', fetchMock);

        await api.upload('/api/v1/audio/gong', aFile(), { method: 'PUT', field: 'gong' });

        const init = fetchMock.mock.calls[0]![1] as RequestInit;
        expect(init.method).toBe('PUT');
        expect((init.body as FormData).get('gong')).toBeInstanceOf(File);
    });

    it('says what was too large, not always «фото»', async () => {
        // The same helper carries recordings now. A sentence naming the wrong
        // medium sends somebody looking for a photograph they never chose.
        const fetchMock = answer(200, {});
        vi.stubGlobal('fetch', fetchMock);

        await expect(
            api.upload('/api/v1/audio/gong', aFile(MAX_UPLOAD_BYTES + 1), {
                tooLarge: 'Файл завеликий — оберіть запис до 10 МБ',
            }),
        ).rejects.toThrow('оберіть запис до 10 МБ');
    });

    it('refuses an oversized file before it goes anywhere near the network', async () => {
        const fetchMock = answer(200, {});
        vi.stubGlobal('fetch', fetchMock);

        await expect(
            api.upload('/api/v1/admin/workers/7/photo', aFile(MAX_UPLOAD_BYTES + 1)),
        ).rejects.toThrow('до 10 МБ');

        // The point of checking on this side: a tablet on factory Wi-Fi would
        // otherwise spend a minute uploading something already doomed.
        expect(fetchMock).not.toHaveBeenCalled();
    });

    it('explains a 413 that arrived as an nginx error page rather than JSON', async () => {
        vi.stubGlobal(
            'fetch',
            vi.fn().mockResolvedValue({
                ok: false,
                status: 413,
                json: () => Promise.reject(new SyntaxError('Unexpected token <')),
            }),
        );

        await expect(api.upload('/api/v1/admin/workers/7/photo', aFile())).rejects.toThrow(
            'до 10 МБ',
        );
    });

    it('keeps the server’s own sentence when there is one', async () => {
        vi.stubGlobal('fetch', answer(422, { detail: 'Файл не є зображенням' }));

        await expect(api.upload('/api/v1/admin/workers/7/photo', aFile())).rejects.toThrow(
            'Файл не є зображенням',
        );
    });

    describe('the transfer count that holds the self-update («Ю-7c»)', () => {
        /**
         * A fetch that stays open until the test answers it, or until its
         * signal aborts, the way a browser's fetch does.
         */
        const openFetch = () => {
            let settle: (value: unknown) => void = () => undefined;
            let fail: (error: unknown) => void = () => undefined;
            const fetchMock = vi.fn(
                (_url: string, init: RequestInit) =>
                    new Promise((resolve, reject) => {
                        settle = resolve;
                        fail = reject;
                        init.signal?.addEventListener('abort', () =>
                            reject(new DOMException('aborted', 'AbortError')),
                        );
                    }),
            );
            vi.stubGlobal('fetch', fetchMock);
            return {
                answer: (status: number, body: unknown = {}) =>
                    settle({
                        ok: status >= 200 && status < 300,
                        status,
                        json: () => Promise.resolve(body),
                    }),
                drop: () => fail(new TypeError('Failed to fetch')),
            };
        };
        const send = (options: Parameters<typeof api.upload>[2] = {}) =>
            api.upload('/api/v1/admin/workers/7/photo', aFile(), options).catch((e: unknown) => e);

        it('is 1 while the request is open and 0 after success', async () => {
            const request = openFetch();
            const done = send();
            expect(transfersInFlight()).toBe(1);

            request.answer(200, { status: 'success' });
            await done;
            expect(transfersInFlight()).toBe(0);
        });

        it('returns to 0 after a 4xx', async () => {
            const request = openFetch();
            const done = send();
            expect(transfersInFlight()).toBe(1);

            request.answer(422, { detail: 'Файл не є зображенням' });
            await expect(done).resolves.toBeInstanceOf(ApiError);
            expect(transfersInFlight()).toBe(0);
        });

        it('returns to 0 after a network error', async () => {
            const request = openFetch();
            const done = send();
            expect(transfersInFlight()).toBe(1);

            request.drop();
            await done;
            expect(transfersInFlight()).toBe(0);
        });

        it('returns to 0 after a cancel', async () => {
            openFetch();
            const controller = new AbortController();
            const done = send({ signal: controller.signal });
            expect(transfersInFlight()).toBe(1);

            controller.abort();
            await done;
            expect(transfersInFlight()).toBe(0);
        });

        it('returns to 0 after the deadline', async () => {
            vi.useFakeTimers();
            openFetch();
            const done = send({ timeoutMs: 1_000 });
            expect(transfersInFlight()).toBe(1);

            await vi.advanceTimersByTimeAsync(1_000);
            await done;
            expect(transfersInFlight()).toBe(0);
        });

        it('is never raised for a file refused before the network', async () => {
            const fetchMock = answer(200, {});
            vi.stubGlobal('fetch', fetchMock);

            const pending = api.upload(
                '/api/v1/admin/workers/7/photo',
                aFile(MAX_UPLOAD_BYTES + 1),
            );
            expect(transfersInFlight()).toBe(0);
            await expect(pending).rejects.toThrow('до 10 МБ');
            expect(transfersInFlight()).toBe(0);
        });
    });
});
