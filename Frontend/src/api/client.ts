// 🔥 ЕТАП 6: Дістаємо базовий URL з оточення (локально це http://localhost:8000, на проді — IP сервера)
const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || '';

export type FetchOptions = RequestInit & {
    params?: Record<string, string | number | boolean>;
};

// 🔥 ЕТАП 5: Позбуваємося `any`. Використовуємо `unknown`
export class ApiError extends Error {
    status: number;
    data: unknown;

    constructor(status: number, data: unknown) {
        // Розумне витягування повідомлення про помилку від FastAPI
        const body = (data ?? {}) as { detail?: unknown; message?: unknown };
        const detail = body.detail;

        // Якщо detail — масив (помилка валідації Pydantic), беремо перше повідомлення
        const firstIssue = Array.isArray(detail) && detail.length > 0
            ? (detail[0] as { msg?: string })?.msg
            : undefined;

        const errorMessage =
            firstIssue
            ?? (typeof detail === 'string' ? detail : undefined)
            ?? (typeof body.message === 'string' ? body.message : undefined)
            ?? `API Error: ${status}`;

        super(errorMessage);
        this.name = 'ApiError';
        this.status = status;
        this.data = data;
    }
}

async function fetchClient<T>(endpoint: string, options: FetchOptions = {}): Promise<T> {
    const { params, headers, ...customOptions } = options;

    // 🔥 ФІКС (Етап 6): Правильно склеюємо базовий URL та ендпоінт.
    // Запобігаємо подвійним слешам (напр. http://...//api/...)
    const cleanEndpoint = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;
    let url = `${API_BASE_URL}${cleanEndpoint}`;

    // Збірка URL з query-параметрами
    if (params) {
        const urlParams = new URLSearchParams();
        Object.entries(params).forEach(([key, value]) => urlParams.append(key, String(value)));
        url += `?${urlParams.toString()}`;
    }

    const config: RequestInit = {
        credentials: 'include', // Завжди передаємо куки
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

        const data = await response.json().catch(() => ({}));

        if (!response.ok) {
            throw new ApiError(response.status, data);
        }

        return data as T;
    } catch (error) {
        if (error instanceof ApiError) throw error;

        console.error('[Network Error]:', error);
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
async function downloadFile(endpoint: string, filename: string, options: FetchOptions = {}): Promise<void> {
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
        response = await fetch(url, { credentials: 'include', headers, ...customOptions });
    } catch (error) {
        console.error('[Network Error]:', error);
        throw new Error("Помилка з'єднання з сервером. Перевірте підключення.");
    }

    if (!response.ok) {
        // A failed download still answers in JSON — that is where FastAPI puts
        // the Ukrainian `detail` explaining why there is no report.
        const data = await response.json().catch(() => ({}));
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

// 🔥 ЕТАП 5: Типізуємо `body` як `unknown`, щоб не пропустити баги
export const api = {
    get: <T>(url: string, options?: FetchOptions) =>
        fetchClient<T>(url, { ...options, method: 'GET' }),

    post: <T>(url: string, body?: unknown, options?: FetchOptions) =>
        fetchClient<T>(url, { ...options, method: 'POST', body: body ? JSON.stringify(body) : undefined }),

    put: <T>(url: string, body?: unknown, options?: FetchOptions) =>
        fetchClient<T>(url, { ...options, method: 'PUT', body: body ? JSON.stringify(body) : undefined }),

    delete: <T>(url: string, options?: FetchOptions) =>
        fetchClient<T>(url, { ...options, method: 'DELETE' }),

    download: downloadFile,
};