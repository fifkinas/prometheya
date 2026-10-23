import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import type { WorkerInfo } from '@/types';

/**
 * PRINT and STAFF replace trips to the wall tablet — see features/staff.
 *
 * TABLES is «О-4»: who may work at each table, decided from the aisle while
 * the shift runs rather than from a desktop in another building.
 *
 * WAREHOUSE is «Ж-4b»: what the foreman took from the warehouse and brought
 * back, recorded by himself on the phone.
 */
export type ForemanStep = 'ATTENDANCE' | 'WORK_LOGS' | 'PRINT' | 'STAFF' | 'TABLES' | 'WAREHOUSE';

/**
 * What «Зберегти зміну» put on screen. Two questions and one refusal.
 *
 * - `initial` — hand today's shift in.
 * - `overwrite` — it has already been handed in once today.
 * - `self-unmarked` — it cannot be handed in yet: the person at the tablet has
 *   not answered for their own day. Not a question, so ConfirmModal draws it
 *   with one button.
 *
 * Declared here rather than beside the modal because this is where the value
 * lives. It used to be written out twice, and the copy in the store was the one
 * that decided what compiled.
 */
export interface ShiftModalConfig {
    show: boolean;
    type: 'initial' | 'overwrite' | 'self-unmarked' | null;
}

interface ForemanUIState {
    foremanStep: ForemanStep;
    searchQuery: string;
    /**
     * The two «Статус» switches on the attendance tab — both on lists everyone.
     *
     * Never in `partialize`, deliberately: they used to be a single-select tab
     * strip, so every tablet that ever tapped it has one of the two stored as
     * `false`, and persisted here the new switches would come up with half the
     * crew hidden on those tablets — precisely what the owner asked to end.
     *
     * Since «К-N11» (12.09.2026) the choice is kept on the ACCOUNT instead:
     * `useAttendanceVisibility` seeds these two from `/foreman/check-session`
     * and writes every change back through `PUT /auth/ui-settings`. What lives
     * here is the working copy the roster filters on, so a shared tablet shows
     * this foreman's lists rather than the last one's.
     */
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
    modalConfig: ShiftModalConfig;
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
     * the «Показано N з M» line names every narrowing and «Скинути фільтри» in
     * the «Всі фільтри» sheet is the way back out (it was a button on the list
     * until «Р-4», 20.09.2026 — the owner had it off the densest screen a
     * foreman touches in a morning).
     */
    clearRosterFilters: () => void;
    setSelectedWorkerId: (id: string) => void;
    setModalConfig: (config: ShiftModalConfig) => void;
    setInfoModalWorker: (worker: WorkerInfo | null) => void;
    setDeleteConfirmWorkerId: (id: number | null) => void;
}

/** Exactly what `partialize` below writes to localStorage. */
type PersistedForemanUI = Pick<ForemanUIState, 'foremanStep' | 'searchQuery' | 'activeFilters'>;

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
            //
            // v2 (11.09.2026) stops storing the presence switches. `partialize`
            // alone would not do it: zustand merges whatever is ALREADY stored
            // over the defaults on load, so a tablet's old `showAbsent: false`
            // would keep hiding the absent people. The migration drops them.
            version: 2,
            // Missing keys fall back to the defaults above — zustand merges the
            // result over the current state.
            migrate: (persisted, version) => {
                const stored = {
                    ...(persisted as PersistedForemanUI & {
                        showPresent?: boolean;
                        showAbsent?: boolean;
                    }),
                };
                delete stored.showPresent;
                delete stored.showAbsent;
                return version < 1 ? { ...stored, activeFilters: {} } : stored;
            },
            partialize: (state): PersistedForemanUI => ({
                foremanStep: state.foremanStep,
                searchQuery: state.searchQuery,
                activeFilters: state.activeFilters,
            }),
        },
    ),
);
