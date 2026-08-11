// src/features/auth/hooks/useWorkerAuth.ts
import { useEffect } from 'react';
import { useLoginMutation, useRegisterMutation } from '@/features/auth/api/useAuthMutations.ts';
import { useSessionQuery } from '../api/authQueries';
import { useAuthStore } from '@/store/useAuthStore';
import { useToast } from '@/components/ui';

export function useWorkerAuth(sessionId: string | null) {
    const toast = useToast();
    const setAuthData = useAuthStore((state) => state.setAuthData);
    const clearAuth = useAuthStore((state) => state.clearAuth);
    const { workerCode, workerName, role } = useAuthStore();

    const {
        data: sessionData,
        isLoading: isCheckingSession,
        isError: isSessionError,
    } = useSessionQuery(sessionId || '');

    const loginMutation = useLoginMutation();
    const registerMutation = useRegisterMutation();

    useEffect(() => {
        if (sessionData?.status === 'success') {
            setAuthData({
                workerCode: sessionData.worker_id ?? null,
                workerName: sessionData.worker_name ?? null,
                role: sessionData.role ?? null,
                hasTg: sessionData.has_tg ?? false,
            });
        } else if (sessionData?.status === 'not_authorized') {
            // The server has already cleared the expired cookie. Without doing the same here,
            // the leftover in localStorage shows the cabinet for a session that no longer exists.
            clearAuth();
        }
    }, [sessionData, setAuthData, clearAuth]);

    const login = (contact_info: string) => {
        loginMutation.mutate(
            { session_id: sessionId || '', contact_info },
            {
                onSuccess: (data) => {
                    if (data.status === 'success') {
                        setAuthData({
                            workerCode: data.worker_id ?? null,
                            workerName: data.worker_name ?? null,
                            role: data.role ?? null,
                            hasTg: data.has_tg ?? false,
                        });
                    } else {
                        toast.error(data.detail || data.message || 'Співробітника не знайдено');
                    }
                },
                // alert() blocked the whole application until "OK" was pressed and could
                // be neither styled nor driven from the keyboard. Toasts now.
                onError: (error: Error) => {
                    toast.error(error.message || 'Сервер не відповідає', 6000);
                },
            },
        );
    };

    const register = (full_name: string, email: string, phone: string, role: string) => {
        registerMutation.mutate(
            { session_id: sessionId || '', full_name, email, phone, role },
            {
                onSuccess: (data) => {
                    if (data.status === 'success') {
                        setAuthData({
                            workerCode: data.worker_id ?? null,
                            workerName: data.worker_name ?? null,
                            role: data.role ?? null,
                            hasTg: data.has_tg ?? false,
                        });
                    } else {
                        toast.error(data.detail || data.message || 'Помилка сервера');
                    }
                },
                onError: (error: Error) => {
                    toast.error(error.message || 'Сервер не відповідає', 6000);
                },
            },
        );
    };

    let status: 'checking' | 'needs_interaction' | 'success' | 'error' = 'checking';

    if (isCheckingSession) {
        status = 'checking';
    } else if (isSessionError || sessionData?.status === 'error') {
        status = 'error';
    } else if (workerCode && workerName) {
        status = 'success';
    } else {
        status = 'needs_interaction';
    }

    return {
        status,
        message: sessionData?.detail || sessionData?.message || '',
        workerNumber: workerCode || '',
        workerName: workerName || '',
        role: role || '',
        isSubmitting: loginMutation.isPending || registerMutation.isPending,
        login,
        register,
    };
}
