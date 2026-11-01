import { useMutation } from '@tanstack/react-query';
import { authApi } from '@/api/authService';
import { positionFor } from '@/lib/position';

/**
 * Login mutation. «СК-25»: the scanned code's position goes with it — the
 * reading the check already took, so the phone is not asked twice.
 */
export const useLoginMutation = () => {
    return useMutation({
        mutationFn: async (data: { session_id: string; contact_info: string }) =>
            authApi.login({
                ...data,
                ...(data.session_id ? { position: await positionFor(data.session_id) } : {}),
            }),
    });
};
