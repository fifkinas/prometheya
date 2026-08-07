import { useQuery } from '@tanstack/react-query';
import { authApi } from '@/api/authService';
import { authKeys } from '@/api/queryKeys';

export const useSessionQuery = (sessionId: string) => {
    return useQuery({
        // Уникальный ключ запроса. React Query использует его для кеширования!
        queryKey: authKeys.session(sessionId),
        queryFn: () => authApi.checkSession(sessionId),
        retry: false, // Не долбим сервер, если сессия истекла
        staleTime: 1000 * 60 * 5, // Считаем данные свежими 5 минут
        enabled: Boolean(sessionId), // Не делаем запрос, если sessionId пустой
    });
};