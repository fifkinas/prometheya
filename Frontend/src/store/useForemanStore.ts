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
    /**
     * Which posts the foreman has hidden — a BLOCK list, keyed by the
     * canonical post key (normalizeRoleKey), not by the raw DB string.
     *
     * `false` hides; absent and `true` both show. It used to be the other way
     * round — a post rendered only if its key was explicitly `true` — and this
     * map is persisted to localStorage. So a tablet nobody had touched showed
     * nobody at all, and a tablet where someone once tapped «Паяльники»
     * remembered only those forever: any post added later in the post
     * dictionary was invisible, with the header still counting the whole
     * factory.
     */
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
    /**
     * Everything that can quietly shorten the roster, undone in one tap.
     *
     * Both halves are persisted, so both outlive the shift, the person and the
     * browser restart: a post hidden by one accidental tap on «Групи посад»,
     * and yesterday's half-typed search. Neither leaves a mark on screen, so
     * «Показати всіх» is the way back out.
     */
    clearRosterFilters: () => void;
    setSelectedWorkerId: (id: string) => void;
    setModalConfig: (config: { show: boolean; type: 'initial' | 'overwrite' | null }) => void;
    setInfoModalWorker: (worker: WorkerInfo | null) => void;
    setDeleteConfirmWorkerId: (id: number | null) => void;
}

/** Exactly what `partialize` below writes to localStorage. */
type PersistedForemanUI = Pick<
    ForemanUIState,
    'foremanStep' | 'searchQuery' | 'showPresent' | 'showAbsent' | 'activeFilters'
>;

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
                        // An absent key means "shown", so the first tap must
                        // hide. Only an explicit `false` counts as hidden.
                        [spec]: state.activeFilters[spec] === false,
                    },
                })),
            setFiltersBatch: (updates) =>
                set((state) => ({
                    activeFilters: { ...state.activeFilters, ...updates },
                })),
            clearRosterFilters: () => set({ activeFilters: {}, searchQuery: '' }),
            setSelectedWorkerId: (id) => set({ selectedWorkerId: id }),
            setModalConfig: (config) => set({ modalConfig: config }),
            setInfoModalWorker: (worker) => set({ infoModalWorker: worker }),
            setDeleteConfirmWorkerId: (id) => set({ deleteConfirmWorkerId: id }),
        }),
        {
            name: 'foreman-ui-storage',
            // v1 inverted what activeFilters means: a stored `true` used to be
            // the ONLY way a post rendered, and now it is the way a post is
            // hidden. Carrying the old map across would hide precisely the
            // posts the foreman had chosen to watch, so it is dropped — every
            // post comes back visible, which is the safe end of that trade.
            version: 1,
            // Only ever called for an older stored version, so there is nothing
            // to branch on. Missing keys fall back to the defaults above —
            // zustand merges the result over the current state.
            migrate: (persisted) => ({ ...(persisted as PersistedForemanUI), activeFilters: {} }),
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
