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
        const detail = (data as Record<string, any>)?.detail;
        const msg = (data as Record<string, any>)?.message;

        // Якщо detail - це масив (наприклад, помилка валідації Zod/Pydantic), беремо перше повідомлення
        const errorMessage = Array.isArray(detail) && detail.length > 0
            ? detail[0].msg
            : (detail || msg || `API Error: ${status}`);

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
};