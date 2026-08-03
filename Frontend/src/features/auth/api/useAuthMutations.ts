import { useMutation } from '@tanstack/react-query';
import { authApi } from '@/api/authService';

// Мутация для логина
export const useLoginMutation = () => {
    return useMutation({
        mutationFn: (data: { session_id: string; contact_info: string }) =>
            authApi.login(data),
    });
};

// Мутация для регистрации
export const useRegisterMutation = () => {
    return useMutation({
        mutationFn: (data: { session_id: string; full_name: string; email: string; phone: string; role: string }) =>
            authApi.register(data),
    });
};