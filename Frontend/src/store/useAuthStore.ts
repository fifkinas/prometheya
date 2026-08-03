import { create } from 'zustand';
import { persist } from 'zustand/middleware';

interface AuthState {
    workerCode: string | null;
    workerName: string | null;
    role: string | null;
    hasTg: boolean;
    setAuthData: (data: Partial<AuthState>) => void;
    clearAuth: () => void;
}

export const useAuthStore = create<AuthState>()(
    persist(
        (set) => ({
            workerCode: null,
            workerName: null,
            role: null,
            hasTg: false,

            setAuthData: (data) => set((state) => ({ ...state, ...data })),

            clearAuth: () => {
                set({ workerCode: null, workerName: null, role: null, hasTg: false });
                window.location.replace('/');
            }
        }),
        {
            name: 'auth-storage', // Ключ, под которым данные будут лежать в браузере
        }
    )
);