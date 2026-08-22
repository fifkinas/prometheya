import { log } from '@/lib/log';

// STAGE 6: take the base URL from the environment (http://localhost:8000 locally, the server IP in production)
const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || '';

// `headers` is narrowed to a plain record: HeadersInit also admits arrays,
// and spreading an array into an object yields numeric indices, not headers.
export type FetchOptions = Omit<RequestInit, 'headers'> & {
    headers?: Record<string, string>;
    params?: Record<string, string | number | boolean>;
};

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
                ? (detail[0] as { msg?: string })?.msg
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
 */
const PUBLIC_401_PREFIXES = ['/api/v1/auth/', '/api/v1/foreman/auth'];

function isSessionDeath(endpoint: string, status: number): boolean {
    if (status !== 401) return false;
    const path = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;
    return !PUBLIC_401_PREFIXES.some((prefix) => path.startsWith(prefix));
}

async function fetchClient<T>(endpoint: string, options: FetchOptions = {}): Promise<T> {
    const { params, headers, ...customOptions } = options;

    // FIX (stage 6): join the base URL and the endpoint correctly.
    // Prevents double slashes (e.g. http://...//api/...)
    const cleanEndpoint = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;
    let url = `${API_BASE_URL}${cleanEndpoint}`;

    // Build the URL with its query parameters
    if (params) {
        const urlParams = new URLSearchParams();
        Object.entries(params).forEach(([key, value]) => urlParams.append(key, String(value)));
        url += `?${urlParams.toString()}`;
    }

    const config: RequestInit = {
        credentials: 'include', // Always send cookies
        headers: {
            'Content-Type': 'application/json',
            ...headers,
        },
        ...customOptions,
    };

    try {
        const response = await fetch(url, config);

        if (response.status === 204) {
            return {} as T;
        }

        const data: unknown = await response.json().catch(() => ({}));

        if (!response.ok) {
            if (isSessionDeath(endpoint, response.status)) sessionExpiredHandler?.();
            throw new ApiError(response.status, data);
        }

        return data as T;
    } catch (error) {
        if (error instanceof ApiError) throw error;

        log.warn('[network] request failed:', error);
        throw new Error("Помилка з'єднання з сервером. Перевірте підключення.");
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
    const { params, headers, ...customOptions } = options;

    const cleanEndpoint = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;
    let url = `${API_BASE_URL}${cleanEndpoint}`;

    if (params) {
        const urlParams = new URLSearchParams();
        Object.entries(params).forEach(([key, value]) => urlParams.append(key, String(value)));
        url += `?${urlParams.toString()}`;
    }

    let response: Response;
    try {
        response = await fetch(url, {
            credentials: 'include',
            ...(headers ? { headers } : {}),
            ...customOptions,
        });
    } catch (error) {
        log.warn('[network] download failed:', error);
        throw new Error("Помилка з'єднання з сервером. Перевірте підключення.");
    }

    if (!response.ok) {
        // A failed download still answers in JSON — that is where FastAPI puts
        // the Ukrainian `detail` explaining why there is no report.
        const data: unknown = await response.json().catch(() => ({}));
        if (isSessionDeath(endpoint, response.status)) sessionExpiredHandler?.();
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
    const { headers, ...customOptions } = options;
    const cleanEndpoint = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;

    let response: Response;
    try {
        response = await fetch(`${API_BASE_URL}${cleanEndpoint}`, {
            method: 'POST',
            credentials: 'include',
            headers: { 'Content-Type': 'application/json', ...(headers ?? {}) },
            body: JSON.stringify(body),
            ...customOptions,
        });
    } catch (error) {
        log.warn('[network] preview failed:', error);
        throw new Error("Помилка з'єднання з сервером. Перевірте підключення.");
    }

    if (!response.ok) {
        const data: unknown = await response.json().catch(() => ({}));
        if (isSessionDeath(endpoint, response.status)) sessionExpiredHandler?.();
        throw new ApiError(response.status, data);
    }

    return response.blob();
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

    delete: <T>(url: string, options?: FetchOptions) =>
        fetchClient<T>(url, { ...options, method: 'DELETE' }),

    download: downloadFile,
    postBlob,
};
