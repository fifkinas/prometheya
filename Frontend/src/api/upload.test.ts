import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { TRANSFERS_SETTLE_MS, transfersInFlight } from '@/lib/transfers';

import { ApiError, setSessionExpiredHandler } from './client';
import { UploadCancelledError, xhrUpload } from './upload';

/**
 * A stand-in for XMLHttpRequest that records what was sent and lets the test
 * finish the request however it likes. jsdom's own XHR would try the network.
 */
class FakeXhr {
    static last: FakeXhr | null = null;

    method = '';
    url = '';
    headers: Record<string, string> = {};
    withCredentials = false;
    body: unknown = null;
    status = 0;
    responseText = '';
    aborted = false;
    upload: { onprogress: ((event: ProgressEvent) => void) | null } = { onprogress: null };
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    onabort: (() => void) | null = null;

    constructor() {
        FakeXhr.last = this;
    }

    open(method: string, url: string) {
        this.method = method;
        this.url = url;
    }

    setRequestHeader(name: string, value: string) {
        this.headers[name] = value;
    }

    send(body: unknown) {
        this.body = body;
    }

    abort() {
        this.aborted = true;
        this.onabort?.();
    }

    progress(loaded: number, total: number, lengthComputable = true) {
        this.upload.onprogress?.({ loaded, total, lengthComputable } as ProgressEvent);
    }

    answer(status: number, body: unknown) {
        this.status = status;
        this.responseText = typeof body === 'string' ? body : JSON.stringify(body);
        this.onload?.();
    }
}

function xhr(): FakeXhr {
    if (!FakeXhr.last) throw new Error('no request was opened');
    return FakeXhr.last;
}

const BODY = new Blob([new Uint8Array(1000)]);
const ENDPOINT = '/api/v1/catalog/battery/7/model3d/pending?name=pack.glb';

describe('xhrUpload', () => {
    beforeEach(() => {
        FakeXhr.last = null;
        vi.stubGlobal('XMLHttpRequest', FakeXhr);
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        vi.useRealTimers();
        setSessionExpiredHandler(null);
    });

    it('sends the raw body with the cookie and the content type', async () => {
        const done = xhrUpload(ENDPOINT, BODY, { contentType: 'model/gltf-binary' });

        expect(xhr().method).toBe('PUT');
        expect(xhr().url).toBe(ENDPOINT);
        expect(xhr().withCredentials).toBe(true);
        expect(xhr().headers['Content-Type']).toBe('model/gltf-binary');
        expect(xhr().body).toBe(BODY);

        xhr().answer(202, { status: 'success', data: { job: null } });
        await expect(done).resolves.toEqual({ status: 'success', data: { job: null } });
    });

    it('reports progress, falling back to the body size when the length is unknown', async () => {
        const seen: { sent: number; total: number }[] = [];
        const done = xhrUpload(ENDPOINT, BODY, {
            contentType: 'model/gltf-binary',
            onProgress: (progress) => seen.push(progress),
        });

        xhr().progress(250, 1000);
        xhr().progress(600, 0, false);
        xhr().answer(202, {});
        await done;

        expect(seen).toEqual([
            { sent: 250, total: 1000 },
            { sent: 600, total: 1000 },
        ]);
    });

    it('turns a refusal into an ApiError with the route’s own sentence', async () => {
        const done = xhrUpload(ENDPOINT, BODY, { contentType: 'model/gltf-binary' });
        xhr().answer(422, { detail: 'Файл не є .glb (двійковим glTF 2.0).' });

        const error = await done.catch((e: unknown) => e);
        expect(error).toBeInstanceOf(ApiError);
        expect((error as ApiError).status).toBe(422);
        expect((error as ApiError).message).toBe('Файл не є .glb (двійковим glTF 2.0).');
    });

    it('says the size sentence when nginx answers 413 with its own page', async () => {
        const done = xhrUpload(ENDPOINT, BODY, {
            contentType: 'model/gltf-binary',
            tooLarge: 'Файл завеликий для сервера',
        });
        xhr().answer(413, '<html>413 Request Entity Too Large</html>');

        await expect(done).rejects.toThrow('Файл завеликий для сервера');
    });

    it('tells the shell the session died on a 401', async () => {
        const expired = vi.fn();
        setSessionExpiredHandler(expired);
        const done = xhrUpload(ENDPOINT, BODY, { contentType: 'model/gltf-binary' });
        xhr().answer(401, { detail: 'Сесія завершилася' });

        await expect(done).rejects.toBeInstanceOf(ApiError);
        expect(expired).toHaveBeenCalledTimes(1);
    });

    it('rejects with UploadCancelledError when the caller aborts', async () => {
        const controller = new AbortController();
        const done = xhrUpload(ENDPOINT, BODY, {
            contentType: 'model/gltf-binary',
            signal: controller.signal,
        });

        controller.abort();
        await expect(done).rejects.toBeInstanceOf(UploadCancelledError);
        expect(xhr().aborted).toBe(true);
    });

    it('never opens a request for a signal that is already aborted', async () => {
        const controller = new AbortController();
        controller.abort();

        await expect(
            xhrUpload(ENDPOINT, BODY, {
                contentType: 'model/gltf-binary',
                signal: controller.signal,
            }),
        ).rejects.toBeInstanceOf(UploadCancelledError);
        expect(FakeXhr.last).toBeNull();
    });

    it('gives up at the deadline with a sentence that names it', async () => {
        vi.useFakeTimers();
        const done = xhrUpload(ENDPOINT, BODY, {
            contentType: 'model/gltf-binary',
            timeoutMs: 900_000,
        });
        const settled = done.catch((e: unknown) => e);

        vi.advanceTimersByTime(900_000);
        const error = await settled;

        expect(xhr().aborted).toBe(true);
        expect((error as Error).message).toBe(
            "Надсилання не завершилося за 15 хвилин. Перевірте зв'язок і спробуйте ще раз.",
        );
    });

    it('says the connection dropped on a network error', async () => {
        const done = xhrUpload(ENDPOINT, BODY, { contentType: 'model/gltf-binary' });
        xhr().onerror?.();

        await expect(done).rejects.toThrow("Зв'язок обірвався під час надсилання.");
    });

    describe('the transfer count that holds the self-update («Ю-7c»)', () => {
        const send = (options: Partial<Parameters<typeof xhrUpload>[2]> = {}) =>
            xhrUpload(ENDPOINT, BODY, { contentType: 'model/gltf-binary', ...options }).catch(
                (e: unknown) => e,
            );

        it('is 1 while the request is open and 0 after success', async () => {
            const done = send();
            expect(transfersInFlight()).toBe(1);

            xhr().answer(202, {});
            await done;
            expect(transfersInFlight()).toBe(0);
        });

        it('returns to 0 after a 4xx', async () => {
            const done = send();
            expect(transfersInFlight()).toBe(1);

            xhr().answer(422, { detail: 'Файл не є .glb (двійковим glTF 2.0).' });
            await done;
            expect(transfersInFlight()).toBe(0);
        });

        it('returns to 0 after a network error', async () => {
            const done = send();
            expect(transfersInFlight()).toBe(1);

            xhr().onerror?.();
            await done;
            expect(transfersInFlight()).toBe(0);
        });

        it('returns to 0 after a cancel', async () => {
            const controller = new AbortController();
            const done = send({ signal: controller.signal });
            expect(transfersInFlight()).toBe(1);

            controller.abort();
            await done;
            expect(transfersInFlight()).toBe(0);
        });

        it('returns to 0 after the deadline', async () => {
            vi.useFakeTimers();
            const done = send({ timeoutMs: 900_000 });
            expect(transfersInFlight()).toBe(1);

            vi.advanceTimersByTime(900_000);
            await done;
            expect(transfersInFlight()).toBe(0);
        });

        it('is never raised for a signal that is already aborted', async () => {
            const controller = new AbortController();
            controller.abort();

            await send({ signal: controller.signal });
            expect(transfersInFlight()).toBe(0);
        });

        it('returns to 0 when the request cannot even be opened', async () => {
            vi.spyOn(FakeXhr.prototype, 'open').mockImplementationOnce(() => {
                throw new Error('bad url');
            });

            const error = await send();
            expect((error as Error).message).toBe('bad url');
            expect(transfersInFlight()).toBe(0);
        });
    });

    it('releases the deadline once the answer arrives', async () => {
        vi.useFakeTimers();
        const done = xhrUpload(ENDPOINT, BODY, { contentType: 'model/gltf-binary' });
        xhr().answer(202, {});
        await done;

        // «Ю-7c»: the transfers' own settle is short; a deadline left behind would outlast it.
        vi.advanceTimersByTime(TRANSFERS_SETTLE_MS);
        expect(vi.getTimerCount()).toBe(0);
    });
});
