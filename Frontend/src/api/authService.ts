// src/api/authService.ts
import { api } from '@/api/client';

// 🔥 The response shape, stated strictly
export interface AuthResponse {
    status: string;
    worker_id?: string;
    worker_name?: string;
    role?: string;
    has_tg?: boolean;
    detail?: string;
    message?: string;
}

export const authApi = {
    checkSession: async (sessionId: string) => {
        return api.get<AuthResponse>(`/api/v1/auth/check?session_id=${sessionId}`);
    },

    login: async (data: { session_id: string; contact_info: string }) => {
        return api.post<AuthResponse>('/api/v1/auth/login', data);
    },

    register: async (data: {
        session_id: string;
        full_name: string;
        email: string;
        phone: string;
        role: string;
    }) => {
        return api.post<AuthResponse>('/api/v1/auth/register', data);
    },

    logout: async () => {
        return api.post<{ status: string }>('/api/v1/auth/logout');
    },
};
