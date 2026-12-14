import { log } from '@/lib/log';
import { beginTransfer } from '@/lib/transfers';

import { API_BASE_URL, ApiError, noticeSessionDeath } from './client';

/**
 * The budget for one big upload — a 3D export of up to 500 MB.
 *
 * 500 MB over a 20 Mbit/s factory Wi-Fi is about 200 s, and the slowest
 * phone on the slowest node takes several times that. 15 minutes matches the
 * `client_body_timeout` / `proxy_read_timeout 900s` of the nginx location that
 * serves the route, so the browser never gives up on a body nginx is still
 * reading, and nginx never waits for a browser that has already gone.
 */
export const MODEL_UPLOAD_DEADLINE_MS = 900_000;

export interface UploadProgress {
    /** Bytes handed to the network so far. */
    sent: number;
    /** The whole body. */
    total: number;
}

/**
 * The person pressed «Скасувати». Thrown so the caller can tell it apart from
 * a failure and say nothing: a cancelled upload is not an error to report.
 */
export class UploadCancelledError extends Error {
    constructor() {
        super('Надсилання скасовано');
        this.name = 'UploadCancelledError';
    }
}

export interface XhrUploadOptions {
    method?: 'PUT' | 'POST';
    contentType: string;
    onProgress?: ((progress: UploadProgress) => void) | undefined;
    signal?: AbortSignal | undefined;
    timeoutMs?: number;
    /** What to say about a 413 whose body is not the route's own sentence. */
    tooLarge?: string;
}

const CONNECTION_LOST =
    "Зв'язок обірвався під час надсилання. Перевірте підключення і спробуйте ще раз.";

/** «15 хвилин» from the deadline, so the sentence follows the number. */
function deadlineWords(timeoutMs: number): string {
    const minutes = Math.round(timeoutMs / 60_000);
    return minutes >= 1 ? `${minutes} хвилин` : `${Math.round(timeoutMs / 1000)} секунд`;
}

function parseBody(text: string): unknown {
    if (!text) return {};
    try {
        return JSON.parse(text);
    } catch {
        return {};
    }
}

/**
 * A raw-body upload that reports its progress.
 *
 * XMLHttpRequest rather than fetch for one reason: fetch has no upload
 * progress events, and a 500 MB body sent behind a spinner for ten minutes is
 * indistinguishable from a hung page. Everything else follows `client.upload`:
 * the cookie travels (`withCredentials`), a 401 on a signed-in route tells the
 * shell the session died, a non-2xx becomes an `ApiError` with the route's own
 * sentence, and a 413 that arrives as nginx's HTML page gets `tooLarge`.
 *
 * The deadline is its own `setTimeout`, not `xhr.timeout`, so vitest's fake
 * timers can drive it — the same reason `withDeadline` in client.ts is hand
 * rolled. The timer, the caller's abort listener and the transfer count
 * («Ю-7c», `lib/transfers.ts`) are released on every path; a settled upload
 * holding the first two is a slow leak on a page nobody reloads, and one
 * holding the count keeps that page off every new build.
 */
export function xhrUpload<T>(endpoint: string, body: Blob, options: XhrUploadOptions): Promise<T> {
    const {
        method = 'PUT',
        contentType,
        onProgress,
        signal,
        timeoutMs = MODEL_UPLOAD_DEADLINE_MS,
        tooLarge,
    } = options;
    const cleanEndpoint = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;

    return new Promise<T>((resolve, reject) => {
        if (signal?.aborted) {
            reject(new UploadCancelledError());
            return;
        }

        // «Ю-7c»: the self-update waits while this transfer is open.
        const endTransfer = beginTransfer();
        const xhr = new XMLHttpRequest();
        let expired = false;
        let cancelled = false;

        const timer = setTimeout(() => {
            expired = true;
            xhr.abort();
        }, timeoutMs);
        const relay = () => {
            cancelled = true;
            xhr.abort();
        };
        signal?.addEventListener('abort', relay, { once: true });

        const release = () => {
            clearTimeout(timer);
            signal?.removeEventListener('abort', relay);
            endTransfer();
        };

        try {
            xhr.open(method, `${API_BASE_URL}${cleanEndpoint}`);
            xhr.withCredentials = true;
            xhr.setRequestHeader('Content-Type', contentType);
        } catch (error) {
            // A request that could not even be opened is not a transfer in flight.
            release();
            reject(error instanceof Error ? error : new Error(CONNECTION_LOST));
            return;
        }

        xhr.upload.onprogress = (event: ProgressEvent) => {
            onProgress?.({
                sent: event.loaded,
                total: event.lengthComputable ? event.total : body.size,
            });
        };

        xhr.onload = () => {
            release();
            const data = parseBody(xhr.responseText);
            if (xhr.status >= 200 && xhr.status < 300) {
                resolve(data as T);
                return;
            }
            noticeSessionDeath(cleanEndpoint, xhr.status, data);
            const detail = (data as { detail?: unknown }).detail;
            const explained =
                xhr.status === 413 && typeof detail !== 'string' && tooLarge
                    ? { detail: tooLarge }
                    : data;
            reject(new ApiError(xhr.status, explained));
        };

        xhr.onerror = () => {
            release();
            log.warn('[network] model upload failed: the connection dropped');
            reject(new Error(CONNECTION_LOST));
        };

        xhr.onabort = () => {
            release();
            if (expired) {
                reject(
                    new Error(
                        `Надсилання не завершилося за ${deadlineWords(timeoutMs)}. Перевірте зв'язок і спробуйте ще раз.`,
                    ),
                );
            } else if (cancelled) {
                reject(new UploadCancelledError());
            } else {
                reject(new Error(CONNECTION_LOST));
            }
        };

        try {
            xhr.send(body);
        } catch (error) {
            release();
            reject(error instanceof Error ? error : new Error(CONNECTION_LOST));
        }
    });
}
