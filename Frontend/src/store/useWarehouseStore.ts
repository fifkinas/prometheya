import { create } from 'zustand';

/**
 * The storekeeper screen's search box. The movement forms used to live here
 * too; since «Ж-4a» they are `useStockActions`, shared with the panel's
 * table, so the two screens cannot drift apart.
 */
interface WarehouseState {
    searchQuery: string;
    setSearchQuery: (query: string) => void;
}

export const useWarehouseStore = create<WarehouseState>((set) => ({
    searchQuery: '',
    setSearchQuery: (query) => set({ searchQuery: query }),
}));
