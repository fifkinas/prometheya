// src/features/auth/hooks/useWorkerAuth.ts
import { useEffect } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useLoginMutation, useRegisterMutation } from '@/features/auth/api/useAuthMutations.ts';
import { useSessionQuery } from '../api/authQueries';
import { useAuthStore } from '@/store/useAuthStore';
import { useToast } from '@/components/ui';
import { foremanApi } from '@/api/foreman.api';
import { foremanKeys } from '@/api/queryKeys';
import { SYSTEM_ROLE_RANK } from '@/lib/roles';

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

    // The demoted-director bug: localStorage kept the old management role, and
    // MobileAuth redirected on it into a panel the person had already lost.
    // Without a `?session=` param there is nothing else to validate the store
    // against, so before trusting a persisted management role, ask the server
    // who the cookie really belongs to now.
    const needsRoleRevalidation =
        !sessionId && Boolean(workerCode) && (SYSTEM_ROLE_RANK[role || ''] ?? 0) > 0;

    const { data: managementCheck, isLoading: isRevalidatingRole } = useQuery({
        queryKey: foremanKeys.session(),
        queryFn: () => foremanApi.checkSession(),
        retry: false,
        staleTime: 0,
        gcTime: 0,
        enabled: needsRoleRevalidation,
    });

    useEffect(() => {
        if (!needsRoleRevalidation || !managementCheck) return;
        if (managementCheck.status === 'success') {
            if (managementCheck.role && managementCheck.role !== role) {
                setAuthData({ role: managementCheck.role });
            }
        } else {
            // The cookie no longer carries a management session. A role change
            // bumps token_version, which kills the old cookie everywhere — so
            // drop the persisted state and let the person sign in again.
            clearAuth();
        }
    }, [needsRoleRevalidation, managementCheck, role, setAuthData, clearAuth]);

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

    if (isCheckingSession || isRevalidatingRole) {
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
