import { create } from 'zustand';

interface WarehouseState {
    searchQuery: string;
    setSearchQuery: (query: string) => void;

    // Controls the transaction modal
    isModalOpen: boolean;
    selectedMaterialId: number | null;
    selectedMaterialName: string;
    transactionType: 'IN' | 'OUT' | null;

    openTransactionModal: (id: number, name: string, type: 'IN' | 'OUT') => void;
    closeModal: () => void;
}

export const useWarehouseStore = create<WarehouseState>((set) => ({
    searchQuery: '',
    setSearchQuery: (query) => set({ searchQuery: query }),

    isModalOpen: false,
    selectedMaterialId: null,
    selectedMaterialName: '',
    transactionType: null,

    openTransactionModal: (id, name, type) =>
        set({
            isModalOpen: true,
            selectedMaterialId: id,
            selectedMaterialName: name,
            transactionType: type,
        }),
    closeModal: () =>
        set({
            isModalOpen: false,
            selectedMaterialId: null,
            selectedMaterialName: '',
            transactionType: null,
        }),
}));
