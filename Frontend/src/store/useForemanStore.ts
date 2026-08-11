import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import type { WorkerInfo } from '@/types';

/** PRINT and STAFF replace trips to the wall tablet — see features/staff. */
export type ForemanStep = 'ATTENDANCE' | 'WORK_LOGS' | 'PRINT' | 'STAFF';

interface ForemanUIState {
    foremanStep: ForemanStep;
    searchQuery: string;
    showPresent: boolean;
    showAbsent: boolean;
    activeFilters: Record<string, boolean>;
    selectedWorkerId: string;
    modalConfig: { show: boolean; type: 'initial' | 'overwrite' | null };
    infoModalWorker: WorkerInfo | null;
    deleteConfirmWorkerId: number | null;

    setForemanStep: (step: ForemanStep) => void;
    setSearchQuery: (query: string) => void;
    setShowPresent: (show: boolean) => void;
    setShowAbsent: (show: boolean) => void;
    toggleFilter: (spec: string) => void;
    setFiltersBatch: (updates: Record<string, boolean>) => void; // NEW FUNCTION
    setSelectedWorkerId: (id: string) => void;
    setModalConfig: (config: { show: boolean; type: 'initial' | 'overwrite' | null }) => void;
    setInfoModalWorker: (worker: WorkerInfo | null) => void;
    setDeleteConfirmWorkerId: (id: number | null) => void;
}

export const useForemanStore = create<ForemanUIState>()(
    persist(
        (set) => ({
            foremanStep: 'ATTENDANCE',
            searchQuery: '',
            showPresent: true,
            showAbsent: true,
            activeFilters: {},
            selectedWorkerId: '',
            modalConfig: { show: false, type: null },
            infoModalWorker: null,
            deleteConfirmWorkerId: null,

            setForemanStep: (step) => set({ foremanStep: step }),
            setSearchQuery: (query) => set({ searchQuery: query }),
            setShowPresent: (show) => set({ showPresent: show }),
            setShowAbsent: (show) => set({ showAbsent: show }),
            toggleFilter: (spec) =>
                set((state) => ({
                    activeFilters: {
                        ...state.activeFilters,
                        [spec]: state.activeFilters[spec] ? false : true,
                    },
                })),
            setFiltersBatch: (updates) =>
                set((state) => ({
                    activeFilters: { ...state.activeFilters, ...updates },
                })),
            setSelectedWorkerId: (id) => set({ selectedWorkerId: id }),
            setModalConfig: (config) => set({ modalConfig: config }),
            setInfoModalWorker: (worker) => set({ infoModalWorker: worker }),
            setDeleteConfirmWorkerId: (id) => set({ deleteConfirmWorkerId: id }),
        }),
        {
            name: 'foreman-ui-storage',
            partialize: (state) => ({
                foremanStep: state.foremanStep,
                searchQuery: state.searchQuery,
                showPresent: state.showPresent,
                showAbsent: state.showAbsent,
                activeFilters: state.activeFilters,
            }),
        },
    ),
);
