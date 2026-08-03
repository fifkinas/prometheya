import { create } from 'zustand';

interface AuthState {
    workerCode: string | null;
    workerName: string | null;
    role: string | null;
    hasTg: boolean;
    setAuthData: (data: Partial<AuthState>) => void;
    clearAuth: () => void;
}

export const useAuthStore = create<AuthState>((set) => ({
    workerCode: null,
    workerName: null,
    role: null,
    hasTg: false,

    setAuthData: (data) => set((state) => ({ ...state, ...data })),

    clearAuth: () => {
        set({ workerCode: null, workerName: null, role: null, hasTg: false });
        // Жесткий редирект, как у тебя и было задумано, чтобы сбросить приложение
        window.location.replace('/');
    }
}));