type FetchOptions = RequestInit & {
    params?: Record<string, string | number | boolean>;
};

class ApiError extends Error {
    status: number;
    data: any;

    constructor(status: number, data: any) {
        super(`API Error: ${status}`);
        this.name = 'ApiError';
        this.status = status;
        this.data = data;
    }
}

async function fetchClient<T>(endpoint: string, options: FetchOptions = {}): Promise<T> {
    const { params, headers, ...customOptions } = options;

    // Сборка URL с query-параметрами (если они есть)
    let url = endpoint;
    if (params) {
        const urlParams = new URLSearchParams();
        Object.entries(params).forEach(([key, value]) => urlParams.append(key, String(value)));
        url += `?${urlParams.toString()}`;
    }

    const config: RequestInit = {
        credentials: 'include', // Всегда передаем куки
        headers: {
            'Content-Type': 'application/json',
            ...headers,
        },
        ...customOptions,
    };

    try {
        const response = await fetch(url, config);

        // Обработка пустых ответов (например, статус 204)
        if (response.status === 204) {
            return {} as T;
        }

        const data = await response.json().catch(() => ({}));

        if (!response.ok) {
            throw new ApiError(response.status, data);
        }

        return data;
    } catch (error) {
        if (error instanceof ApiError) throw error;
        // Глобальная обработка таймаутов или упавшего интернета
        console.error('[Network Error]:', error);
        throw new Error('Помилка з\'єднання з сервером');
    }
}

export const api = {
    get: <T>(url: string, options?: FetchOptions) => fetchClient<T>(url, { ...options, method: 'GET' }),
    post: <T>(url: string, body?: any, options?: FetchOptions) => fetchClient<T>(url, { ...options, method: 'POST', body: JSON.stringify(body) }),
    put: <T>(url: string, body?: any, options?: FetchOptions) => fetchClient<T>(url, { ...options, method: 'PUT', body: JSON.stringify(body) }),
    delete: <T>(url: string, options?: FetchOptions) => fetchClient<T>(url, { ...options, method: 'DELETE' }),
};