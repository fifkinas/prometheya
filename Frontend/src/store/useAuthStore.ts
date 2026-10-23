import { create } from 'zustand';
import { persist } from 'zustand/middleware';

interface AuthState {
    /** The payroll number. */
    workerCode: string | null;
    /**
     * The card's own id («И-6h»): how a phone knows a table's occupant is
     * itself, since no table view carries the payroll number. Absent from a
     * store written before the field, until the next `/auth/check`.
     */
    workerId?: number | null;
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
            workerId: null,
            workerName: null,
            role: null,
            hasTg: false,

            setAuthData: (data) => set((state) => ({ ...state, ...data })),

            clearAuth: () => {
                set({
                    workerCode: null,
                    workerId: null,
                    workerName: null,
                    role: null,
                    hasTg: false,
                });
            },
        }),
        {
            name: 'auth-storage', // The key the data is stored under in the browser
        },
    ),
);
