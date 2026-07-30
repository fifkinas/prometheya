// Шлях: Frontend/src/store/useAuthStore.ts
import { create } from 'zustand';

interface AuthState {
    workerCode: string | null;
    workerName: string | null;
    role: string | null;
    hasTg: boolean;
    isAuthChecking: boolean;

    // Екшени
    setAuthData: (data: Partial<AuthState>) => void;
    logout: () => void;
    checkSession: () => Promise<void>;
}

export const useAuthStore = create<AuthState>((set) => ({
    workerCode: null,
    workerName: null,
    role: null,
    hasTg: false,
    isAuthChecking: true,

    setAuthData: (data) => set((state) => ({ ...state, ...data })),

    logout: async () => {
        try {
            await fetch('/api/v1/auth/logout', { method: 'POST', credentials: 'include' });
        } finally {
            set({ workerCode: null, workerName: null, role: null, hasTg: false });
            window.location.href = '/';
        }
    },

    checkSession: async () => {
        set({ isAuthChecking: true });
        try {
            const res = await fetch(`/api/v1/auth/check?t=${Date.now()}`, { credentials: 'include' });
            const data = await res.json();

            if (res.ok && data.status === 'success') {
                set({
                    workerCode: data.worker_id,
                    workerName: data.worker_name,
                    role: data.role,
                    hasTg: data.has_tg,
                    isAuthChecking: false
                });
            } else {
                set({ isAuthChecking: false });
            }
        } catch (error) {
            console.error("Auth check failed:", error);
            set({ isAuthChecking: false });
        }
    }
}));