import { log } from '@/lib/log';
import { beginTransfer } from '@/lib/transfers';

// STAGE 6: take the base URL from the environment (http://localhost:8000 locally, the server IP in production)
// Exported for `upload.ts`, the one transport that cannot be a fetch.
export const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || '';

type QueryValue = string | number | boolean;

/** The query string of `params`, a list value repeated under its key. */
export function queryString(params: NonNullable<FetchOptions['params']>): string {
    const urlParams = new URLSearchParams();
    Object.entries(params).forEach(([key, value]) => {
        const values: readonly QueryValue[] = Array.isArray(value) ? value : [value as QueryValue];
        values.forEach((item) => urlParams.append(key, String(item)));
    });
    return urlParams.toString();
}

// `headers` is narrowed to a plain record: HeadersInit also admits arrays,
// and spreading an array into an object yields numeric indices, not headers.
export type FetchOptions = Omit<RequestInit, 'headers'> & {
    headers?: Record<string, string>;
    /** A list value is sent as the key repeated, once per item (`employment=a&employment=b`). */
    params?: Record<string, QueryValue | readonly QueryValue[]>;
    /**
     * Override the deadline for this one call. For a route that is genuinely
     * slower than the rest — raising the floor for everybody instead is how a
     * deadline stops being one.
     */
    timeoutMs?: number;
};

/**
 * How long a request may go unanswered before it counts as a failure.
 *
 * There was no limit here at all until 24.08.2026, and that is what turned a
 * network outage into an application that looked like it had hung. The
 * factory server's DHCP lease moved it off 192.168.0.109; the router went on
 * forwarding 80/443 to the old address, so every packet fell into a black
 * hole — and a black hole is the one failure TCP cannot report quickly, it
 * just retries the handshake for a minute or two. Meanwhile the phone sat on
 * «Перевіряємо сесію», because `useSessionQuery` reports `isLoading` for
 * exactly as long as the promise is unsettled, and the reload everybody
 * reaches for restarts the wait from the beginning. The honest error screen —
 * «Немає зв'язку із сервером» with a «Спробувати ще раз» button — was already
 * written and sitting right there; nothing could ever reach it.
 *
 * 20 s: longer than any healthy answer on the plant LAN, short enough that a
 * foreman learns the truth instead of watching a wheel spin.
 */
const REQUEST_TIMEOUT_MS = 20_000;

/**
 * The budget for the two routes that move a file instead of a JSON document —
 * the Excel export and the label-preview bitmap. It matches
 * `proxy_read_timeout 300s` in Frontend/nginx.conf on purpose: a tighter limit
 * on this side would abort a report that nginx is still perfectly willing to
 * wait for, which is a regression dressed up as a fix.
 */
const TRANSFER_TIMEOUT_MS = 300_000;

/**
 * A signal that fires when the budget runs out — or when the caller's own
 * signal does, whichever comes first.
 *
 * Hand-rolled rather than `AbortSignal.timeout()` / `AbortSignal.any()`, for
 * two reasons that both bite here: those want Chrome 103 / 116 and nothing in
 * this repo pins what the wall tablets run, and they are invisible to vitest's
 * fake timers, so none of the behaviour above could be covered by a test.
 *
 * `release()` has to run on every path, success included. A settled request
 * still holding a live timer is the same slow leak the object URL further down
 * guards against, on tablets nobody reloads for weeks.
 */
function withDeadline(timeoutMs: number, caller?: AbortSignal | null) {
    const controller = new AbortController();
    let expired = false;

    const timer = setTimeout(() => {
        expired = true;
        controller.abort();
    }, timeoutMs);

    const relay = () => controller.abort();
    if (caller) {
        if (caller.aborted) relay();
        else caller.addEventListener('abort', relay, { once: true });
    }

    return {
        signal: controller.signal,
        /** Whether it was the deadline that killed the request, not the caller. */
        expired: () => expired,
        release: () => {
            clearTimeout(timer);
            caller?.removeEventListener('abort', relay);
        },
    };
}

/**
 * A request that never got an answer: the fetch was rejected, or the deadline
 * ran out. An `Error` like any other to every caller that only shows
 * `message`; a class of its own so the station's outbox («СК-20») can tell it
 * from a refusal without reading the sentence.
 */
export class NetworkError extends Error {
    constructor(message: string) {
        super(message);
        this.name = 'NetworkError';
    }
}

/**
 * What a write says when the device had no link as it started («АУ-1»): nothing
 * has left it. Written for a person's press, which is repeated by hand. A
 * caller that sends again by itself (an order's draft, the beat of a tablet
 * with no table) says so in its own words instead.
 */
export const NOT_SENT_OFFLINE =
    "Немає мережі: нічого не надіслано. Спробуйте ще раз, коли зв'язок повернеться.";

/**
 * The Ukrainian sentence for a request that never came back, told apart from
 * one that could not go out at all. «Перевірте підключення» is useless advice
 * when the Wi-Fi is fine and it is the server that has gone quiet.
 */
function networkFailure(
    error: unknown,
    expired: boolean,
    what: string,
    startedOffline = false,
): Error {
    log.warn(`[network] ${what} failed:`, error);
    // Offline a fetch fails at once. One that ran its whole time was in the air
    // whatever the browser said, so «nothing was sent» is not known.
    if (startedOffline && !expired) return new NetworkError(NOT_SENT_OFFLINE);
    return expired
        ? new NetworkError("Сервер не відповідає. Перевірте зв'язок і спробуйте ще раз.")
        : new NetworkError("Помилка з'єднання з сервером. Перевірте підключення.");
}

// STAGE 5: get rid of `any`. Use `unknown`
export class ApiError extends Error {
    status: number;
    data: unknown;
    /**
     * The same refusal in a form a screen can branch on — `duplicate_name` and
     * the like, sent beside `detail` by the backend's DomainError handler.
     *
     * Null for everything that does not carry one, which is most answers. The
     * point is that a panel offering a way out of a refusal no longer has to
     * search the Ukrainian sentence for a substring: the registration form did
     * exactly that, so rewording a message quietly changed which field the
     * error landed under.
     */
    code: string | null;

    constructor(status: number, data: unknown) {
        // Extract FastAPI's error message intelligently
        const body = (data ?? {}) as { detail?: unknown; message?: unknown; code?: unknown };
        const detail = body.detail;

        // If detail is an array (a Pydantic validation error), take the first message
        const firstIssue =
            Array.isArray(detail) && detail.length > 0
                ? // pydantic prefixes whatever a validator raised with «Value
                  // error, », and what follows it here is always the Ukrainian
                  // sentence written for the screen — the constraint's own
                  // words, which is what the toast has to read. Same repair as
                  // the battery import makes on its side of the wire.
                  (detail[0] as { msg?: string })?.msg?.replace(/^Value error, /, '')
                : undefined;

        const errorMessage =
            firstIssue ??
            (typeof detail === 'string' ? detail : undefined) ??
            (typeof body.message === 'string' ? body.message : undefined) ??
            `API Error: ${status}`;

        super(errorMessage);
        this.name = 'ApiError';
        this.status = status;
        this.data = data;
        this.code = typeof body.code === 'string' ? body.code : null;
    }
}

/**
 * Whether a failed write may be sent again later, unchanged («СК-20», plan
 * P-32 D4): the request never got an answer (a `NetworkError` — no network,
 * or the deadline), or the answer came from the server falling, not from the
 * server deciding — nginx's 502/503/504 while the backend container is
 * swapped, and the application's own 5xx. Never a 4xx: an `ApiError` below
 * 500 is the server's word about this write, and it is shown, not queued
 * (invariant 29). Only a write the server can take twice without harm may be
 * retried this way — the station scan, whose `client_id` makes a resend
 * answer the first send.
 */
export function isRetriable(error: unknown): boolean {
    if (error instanceof NetworkError) return true;
    return error instanceof ApiError && error.status >= 500;
}

/**
 * Notified when a request comes back 401 on a route that only a signed-in
 * session can reach — the cookie expired, or somebody changed this person's
 * role and the bumped token_version retired it.
 *
 * Registered once by the application shell. Without it every caller was left
 * to notice a dead session on its own, which none of them did: the panels kept
 * their empty tables and the person had no way to learn they had been signed
 * out short of reloading the page (owner report, 19.08.2026).
 *
 * Fired on every offending answer, not once — several queries fail together
 * and deduplicating here would need state that nothing ever resets. The
 * subscriber makes it idempotent instead.
 */
type SessionExpiredHandler = () => void;

let sessionExpiredHandler: SessionExpiredHandler | null = null;

export function setSessionExpiredHandler(handler: SessionExpiredHandler | null): void {
    sessionExpiredHandler = handler;
}

/**
 * Routes where 401 is an ordinary answer rather than a dead session.
 *
 * The login endpoints say 401 for a stale QR code and for a wrong password —
 * signing the worker out at that moment would break the one flow that is
 * trying to sign them IN, and the kiosk would loop.
 *
 * The three table routes of a worker's phone (/w/:code) answer 401 to a phone
 * that is not signed in, and the screen answers it with the login form under
 * the table's name. Treating that as a dead session would send the phone to
 * '/' and lose which table was scanned.
 */
const PUBLIC_401_PREFIXES = [
    '/api/v1/auth/',
    // «СК-45»: the door from home and its reads. A 401 there is a home session
    // that ended, and the home cabinet answers it with the login form and the
    // server's sentence; the floor's session-expired gate has nothing to end.
    '/api/v1/home/',
    '/api/v1/foreman/auth',
    '/api/v1/production/workplace/',
    '/api/v1/production/bind',
    '/api/v1/production/release',
];

function isSessionDeath(endpoint: string, status: number): boolean {
    if (status !== 401) return false;
    const path = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;
    return !PUBLIC_401_PREFIXES.some((prefix) => path.startsWith(prefix));
}

/**
 * «Х-4» (08.10.2026): a promotion into a password post keeps the session, and
 * the server holds it to the promotion screen until the password and the
 * Telegram bot are in place — every other route answers 403 with
 * `code: "promotion_pending"` and the step that is missing.
 *
 * Registered once by the application shell, the way the session handler is,
 * and fired on every such answer; the subscriber makes it idempotent.
 */
export interface PromotionPending {
    step: 'password' | 'telegram';
    post: string;
    reset: boolean;
}

type PromotionPendingHandler = (pending: PromotionPending) => void;

let promotionPendingHandler: PromotionPendingHandler | null = null;

export function setPromotionPendingHandler(handler: PromotionPendingHandler | null): void {
    promotionPendingHandler = handler;
}

function promotionPendingOf(status: number, data: unknown): PromotionPending | null {
    if (status !== 403 || !data || typeof data !== 'object') return null;
    const body = data as { code?: unknown; step?: unknown; post?: unknown; reset?: unknown };
    if (body.code !== 'promotion_pending') return null;
    if (body.step !== 'password' && body.step !== 'telegram') return null;
    return {
        step: body.step,
        post: typeof body.post === 'string' ? body.post : '',
        reset: body.reset === true,
    };
}

/**
 * The same notice for an answer that is not a refusal. `/foreman/check-session`
 * reports a pending promotion inside a 200, because the panel reads every one
 * of its states from that body rather than from the status.
 */
export function announcePromotionPending(pending: PromotionPending): void {
    promotionPendingHandler?.(pending);
}

/**
 * Set by the promotion screen while it waits for the Telegram button: the
 * password route ended every cookie the person held, this one included, and
 * the next cookie is minted by the confirmation poll. Whatever the page under
 * the screen asks for in between answers 401, and that is expected — sending
 * the person to the login form there would abandon the confirmation.
 */
let sessionDeathExpected = false;

export function expectSessionDeath(expected: boolean): void {
    sessionDeathExpected = expected;
}

/**
 * What every transport does with a refusal before throwing it: a dead session
 * goes to the session handler, a pending promotion to the promotion handler.
 */
function noticeRefusal(endpoint: string, status: number, data: unknown): void {
    if (!sessionDeathExpected && isSessionDeath(endpoint, status)) sessionExpiredHandler?.();
    const pending = promotionPendingOf(status, data);
    if (pending) promotionPendingHandler?.(pending);
}

/**
 * The same notice for a transport that does not go through `fetchClient` —
 * the XMLHttpRequest upload in `upload.ts`, which exists only because fetch
 * reports no upload progress. Without it a 401 there would leave the panel
 * believing it was still signed in.
 */
export function noticeSessionDeath(endpoint: string, status: number, data?: unknown): void {
    noticeRefusal(endpoint, status, data);
}

async function fetchClient<T>(endpoint: string, options: FetchOptions = {}): Promise<T> {
    const { params, headers, timeoutMs, signal, ...customOptions } = options;

    // FIX (stage 6): join the base URL and the endpoint correctly.
    // Prevents double slashes (e.g. http://...//api/...)
    const cleanEndpoint = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;
    let url = `${API_BASE_URL}${cleanEndpoint}`;

    // Build the URL with its query parameters
    if (params) {
        url += `?${queryString(params)}`;
    }

    const deadline = withDeadline(timeoutMs ?? REQUEST_TIMEOUT_MS, signal);
    // Read before the request leaves: a link lost on the way is not «offline»,
    // the server may have the request already.
    const startedOffline = !navigator.onLine && (options.method ?? 'GET') !== 'GET';

    const config: RequestInit = {
        credentials: 'include', // Always send cookies
        headers: {
            'Content-Type': 'application/json',
            ...headers,
        },
        ...customOptions,
        // After the spread, never before: a caller must not be able to hand in
        // a signal that quietly replaces the deadline. Theirs is merged into
        // it by withDeadline instead.
        signal: deadline.signal,
    };

    try {
        const response = await fetch(url, config);

        if (response.status === 204) {
            return {} as T;
        }

        const data: unknown = await response.json().catch(() => ({}));

        if (!response.ok) {
            noticeRefusal(endpoint, response.status, data);
            throw new ApiError(response.status, data);
        }

        return data as T;
    } catch (error) {
        if (error instanceof ApiError) throw error;

        throw networkFailure(error, deadline.expired(), 'request', startedOffline);
    } finally {
        deadline.release();
    }
}

/**
 * Excel report download.
 *
 * Reports are the one place the backend answers with a file instead of JSON,
 * so `fetchClient` cannot serve them — it always parses the body as JSON.
 * Both report screens used to hand-roll this: build the URL, remember
 * `credentials`, unwrap the error body, create an object URL, and remember to
 * revoke it. One of the two forgot the revoke, and both wrote the failure
 * message differently.
 *
 * Errors surface as the same `ApiError` as every other route, so a caller can
 * show `error.message` without caring which shape the answer had.
 */
async function downloadFile(
    endpoint: string,
    filename: string,
    options: FetchOptions = {},
): Promise<void> {
    const { params, headers, timeoutMs, signal, ...customOptions } = options;

    const cleanEndpoint = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;
    let url = `${API_BASE_URL}${cleanEndpoint}`;

    if (params) {
        url += `?${queryString(params)}`;
    }

    // The transfer budget, not the JSON one — and it has to cover reading the
    // body, not just the handshake, because on a report that is where the wait
    // actually is. Hence one deadline around the whole function.
    const deadline = withDeadline(timeoutMs ?? TRANSFER_TIMEOUT_MS, signal);

    try {
        const response = await fetch(url, {
            credentials: 'include',
            ...(headers ? { headers } : {}),
            ...customOptions,
            signal: deadline.signal,
        });

        if (!response.ok) {
            // A failed download still answers in JSON — that is where FastAPI
            // puts the Ukrainian `detail` explaining why there is no report.
            const data: unknown = await response.json().catch(() => ({}));
            noticeRefusal(endpoint, response.status, data);
            throw new ApiError(response.status, data);
        }

        const blob = await response.blob();
        const objectUrl = window.URL.createObjectURL(blob);
        try {
            const link = document.createElement('a');
            link.href = objectUrl;
            link.download = filename;
            document.body.appendChild(link);
            link.click();
            link.remove();
        } finally {
            // Without this the whole .xlsx stays in memory until the tab closes,
            // and these tablets are not reloaded for weeks.
            window.URL.revokeObjectURL(objectUrl);
        }
    } catch (error) {
        if (error instanceof ApiError) throw error;

        throw networkFailure(error, deadline.expired(), 'download');
    } finally {
        deadline.release();
    }
}

/**
 * A POST whose answer is an image rather than JSON.
 *
 * One caller: the label preview. `render_label_preview` returns the exact
 * bitmap the printer will burn, and `fetchClient` always parses the body as
 * JSON. A refused preview still answers in JSON — that is where the Ukrainian
 * `detail` lives — so failures surface as the same `ApiError` as everywhere
 * else and a caller can show `error.message` without knowing the difference.
 *
 * Returns the Blob and not an object URL, deliberately: whoever renders it has
 * to revoke it, and handing back a URL is how the Excel download once leaked
 * one for the lifetime of a tab that stays open for weeks.
 */
async function postBlob(
    endpoint: string,
    body: unknown,
    options: FetchOptions = {},
): Promise<Blob> {
    return (await postBlobWithHeaders(endpoint, body, options)).blob;
}

/**
 * `postBlob`, with the answer's headers beside the body.
 *
 * The label preview's `X-Label-Exact` («НЛ-1a») says whether the picture IS
 * the sticker (a printer on «Малюнок») or an imitation of the printer's own
 * font — the one thing about a PNG its pixels cannot say.
 */
async function postBlobWithHeaders(
    endpoint: string,
    body: unknown,
    options: FetchOptions = {},
): Promise<{ blob: Blob; headers: Headers }> {
    const { headers, timeoutMs, signal, ...customOptions } = options;
    const cleanEndpoint = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;

    // Same reasoning as the download: a bitmap is a transfer, and the deadline
    // has to still be running while the body is read.
    const deadline = withDeadline(timeoutMs ?? TRANSFER_TIMEOUT_MS, signal);

    try {
        const response = await fetch(`${API_BASE_URL}${cleanEndpoint}`, {
            method: 'POST',
            credentials: 'include',
            headers: { 'Content-Type': 'application/json', ...(headers ?? {}) },
            body: JSON.stringify(body),
            ...customOptions,
            signal: deadline.signal,
        });

        if (!response.ok) {
            const data: unknown = await response.json().catch(() => ({}));
            noticeRefusal(endpoint, response.status, data);
            throw new ApiError(response.status, data);
        }

        return { blob: await response.blob(), headers: response.headers };
    } catch (error) {
        if (error instanceof ApiError) throw error;

        throw networkFailure(error, deadline.expired(), 'preview');
    } finally {
        deadline.release();
    }
}

/**
 * The largest file this plumbing will carry, in bytes.
 *
 * One number, checked in three places on the way to the disk: here, in nginx
 * (`client_max_body_size 15m` — the file plus its multipart envelope), and in
 * the backend route, which is the only one of the three an attacker cannot
 * skip. The check on this side exists purely so a person on a tablet learns
 * about a 40 MB photo in a second instead of after uploading it over factory
 * Wi-Fi.
 */
export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;

/**
 * Said by the browser and by nginx alike, so it is written once.
 *
 * Photographs were the only thing this carried when it was written, and a
 * sentence naming the wrong medium is worse than a vague one — hence
 * `tooLarge` below, which every other kind of upload passes.
 */
const TOO_LARGE = 'Файл завеликий - оберіть фото до 10 МБ';

export type UploadOptions = FetchOptions & {
    /** The multipart field name the route reads. */
    field?: string;
    /**
     * What to say about a file over the limit, when «фото» is not what was
     * being uploaded. Match the route's own 413 wording: the same file can be
     * refused here or by nginx or by the backend, and one file should not get
     * three different sentences about it.
     */
    tooLarge?: string;
    /**
     * A stricter ceiling than `MAX_UPLOAD_BYTES` for one kind of upload.
     *
     * A 3D model is capped at 6 MB rather than 10: that is the number
     * `catalog_media` refuses at, and it is not a guess about bandwidth but a
     * measurement — the plant's optimised pack is 4.6 MB, and anything much
     * over it means the export skipped the resize step. Passing the route's
     * own limit here is what stops a director watching an 8 MB upload finish
     * and only then being told it was never going to be accepted.
     */
    maxBytes?: number;
};

/**
 * A POST that carries a file instead of a JSON document.
 *
 * `Content-Type` is deliberately absent. Every other helper here hard-codes
 * `application/json`, and a multipart body needs a header the browser can only
 * write itself — it ends in a boundary token generated with the FormData, so
 * setting the header by hand produces a request the server cannot parse.
 *
 * The error path is the reason this is not three lines. A body over the limit
 * is refused by **nginx**, not by the application, and nginx answers with an
 * HTML error page: `response.json()` throws on it, and the caller would get
 * «Помилка з'єднання» for a file that arrived perfectly well. So the body is
 * parsed defensively and 413 gets its own sentence regardless of what came
 * back in it.
 */
async function upload<T>(endpoint: string, file: File, options: UploadOptions = {}): Promise<T> {
    // `method` is read out of the options rather than left to the spread
    // below: a PUT that replaces something (the gong) and a POST that adds one
    // (a photograph, a slot's recording) both come through here, and which
    // verb wins should not depend on the order two object literals merge in.
    const {
        field = 'file',
        tooLarge = TOO_LARGE,
        maxBytes = MAX_UPLOAD_BYTES,
        method = 'POST',
        headers,
        timeoutMs,
        signal,
        ...customOptions
    } = options;
    const cleanEndpoint = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;

    if (file.size > maxBytes) {
        throw new ApiError(413, { detail: tooLarge });
    }

    const form = new FormData();
    form.append(field, file, file.name);

    // The transfer budget: 8 MB over factory Wi-Fi, and then a couple of
    // seconds of segmentation before the answer comes back.
    const deadline = withDeadline(timeoutMs ?? TRANSFER_TIMEOUT_MS, signal);
    // «Ю-7c»: the self-update waits while this transfer is open. Taken after
    // the size check, so a file refused here never raises the count.
    const endTransfer = beginTransfer();

    try {
        const response = await fetch(`${API_BASE_URL}${cleanEndpoint}`, {
            method,
            credentials: 'include',
            ...(headers ? { headers } : {}),
            body: form,
            ...customOptions,
            signal: deadline.signal,
        });

        const data: unknown = await response.json().catch(() => ({}));

        if (!response.ok) {
            noticeRefusal(endpoint, response.status, data);
            const detail = (data as { detail?: unknown }).detail;
            const explained =
                response.status === 413 && typeof detail !== 'string' ? { detail: tooLarge } : data;
            throw new ApiError(response.status, explained);
        }

        return data as T;
    } catch (error) {
        if (error instanceof ApiError) throw error;

        throw networkFailure(error, deadline.expired(), 'upload');
    } finally {
        deadline.release();
        endTransfer();
    }
}

// STAGE 5: type `body` as `unknown` so bugs are not waved through
export const api = {
    get: <T>(url: string, options?: FetchOptions) =>
        fetchClient<T>(url, { ...options, method: 'GET' }),

    post: <T>(url: string, body?: unknown, options?: FetchOptions) =>
        fetchClient<T>(url, {
            ...options,
            method: 'POST',
            ...(body ? { body: JSON.stringify(body) } : {}),
        }),

    put: <T>(url: string, body?: unknown, options?: FetchOptions) =>
        fetchClient<T>(url, {
            ...options,
            method: 'PUT',
            ...(body ? { body: JSON.stringify(body) } : {}),
        }),

    /**
     * Send only the fields that changed.
     *
     * `body ?? {}` rather than the `body ? …` the verbs above use, and the
     * difference is the no-argument call: those send no body at all, which a
     * route declaring a pydantic model answers with a 422. `{}` is a legal
     * PATCH meaning «change nothing», and that is the honest thing to send.
     *
     * The point of the verb is that an omitted key and a key sent as `null`
     * are different instructions — «не чіпати» and «стерти» — so a caller
     * must never pad the payload out with the fields it did not touch.
     */
    patch: <T>(url: string, body?: unknown, options?: FetchOptions) =>
        fetchClient<T>(url, {
            ...options,
            method: 'PATCH',
            body: JSON.stringify(body ?? {}),
        }),

    delete: <T>(url: string, options?: FetchOptions) =>
        fetchClient<T>(url, { ...options, method: 'DELETE' }),

    download: downloadFile,
    postBlob,
    postBlobWithHeaders,
    upload,
};
