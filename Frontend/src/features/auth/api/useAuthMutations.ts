import { useMutation } from '@tanstack/react-query';
import { authApi } from '@/api/authService';

// Login mutation
export const useLoginMutation = () => {
    return useMutation({
        mutationFn: (data: { session_id: string; contact_info: string }) => authApi.login(data),
    });
};

// Registration mutation
export const useRegisterMutation = () => {
    return useMutation({
        mutationFn: (data: {
            session_id: string;
            full_name: string;
            email: string;
            phone: string;
            role: string;
        }) => authApi.register(data),
    });
};
