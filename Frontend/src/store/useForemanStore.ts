import { create } from 'zustand';

interface ForemanState {
    attendanceFilter: 'ALL' | 'PRESENT' | 'ABSENT';
    searchQuery: string;
    setAttendanceFilter: (filter: 'ALL' | 'PRESENT' | 'ABSENT') => void;
    setSearchQuery: (query: string) => void;
}

export const useForemanStore = create<ForemanState>((set) => ({
    attendanceFilter: 'ALL',
    searchQuery: '',
    setAttendanceFilter: (filter) => set({ attendanceFilter: filter }),
    setSearchQuery: (query) => set({ searchQuery: query }),
}));